// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import PlayerStatusSidebar from './PlayerStatusSidebar'
import type { SessionState } from './api'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const baseRoom: SessionState = {
  session_code: 'ABCD',
  status: 'guessing',
  state_version: 7,
  current_round: 3,
  total_rounds: 3,
  max_players: 6,
  round_deadline: null,
  players: [
    { player_id: 'p1', name: 'Alice', is_host: true, is_ready: true },
    { player_id: 'p2', name: 'Bob', is_host: false, is_ready: true },
  ],
  prompted_player_ids: ['p1', 'p2'],
  submitted_player_ids: ['p1'],
  guessed_player_ids: ['p1'],
  voted_player_ids: [],
}

it('shows completion chips and host controls with Are You Sure confirmation', async () => {
  const fetchMock = vi.fn<typeof fetch>(async () =>
    new Response(JSON.stringify({ ...baseRoom, status: 'guess_reveal', state_version: 8 })),
  )
  vi.stubGlobal('fetch', fetchMock)
  const onState = vi.fn()

  render(
    <PlayerStatusSidebar
      session={{ session_code: 'ABCD', player_id: 'p1', player_token: 'tok1' }}
      room={baseRoom}
      onState={onState}
    />,
  )

  expect(screen.getByLabelText('Alice Prompt done')).toBeTruthy()
  expect(screen.getByLabelText('Bob Compose pending')).toBeTruthy()
  expect(screen.getByLabelText('Alice Guess done')).toBeTruthy()
  expect(screen.getByLabelText('Bob Vote pending')).toBeTruthy()

  fireEvent.click(screen.getByRole('button', { name: 'Advance Game' }))
  expect(screen.getByRole('dialog')).toBeTruthy()
  expect(screen.getByText('Are You Sure?')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(fetchMock).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Advance Game' }))
  const dialog = screen.getByRole('dialog')
  const confirmButtons = screen.getAllByRole('button', { name: 'Advance Game' })
  fireEvent.click(confirmButtons[confirmButtons.length - 1])
  await waitFor(() => expect(onState).toHaveBeenCalled())
  expect(dialog).toBeTruthy()
  expect(String(fetchMock.mock.calls[0][0])).toContain('/sessions/ABCD/advance')
})

it('hides host controls for non-hosts and confirms End Game / Leave Game', async () => {
  const fetchMock = vi.fn<typeof fetch>(async () =>
    new Response(JSON.stringify({ ...baseRoom, status: 'finished', state_version: 8 })),
  )
  vi.stubGlobal('fetch', fetchMock)
  const onExit = vi.fn()

  const { unmount } = render(
    <PlayerStatusSidebar
      session={{ session_code: 'ABCD', player_id: 'p2', player_token: 'tok2' }}
      room={baseRoom}
      onExit={onExit}
    />,
  )
  expect(screen.queryByRole('button', { name: 'Advance Game' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'End Game' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Leave Game' }))
  expect(screen.getByText('Are You Sure?')).toBeTruthy()
  const leaveButtons = screen.getAllByRole('button', { name: 'Leave Game' })
  fireEvent.click(leaveButtons[leaveButtons.length - 1])
  await waitFor(() => expect(onExit).toHaveBeenCalledOnce())
  expect(fetchMock.mock.calls[0][1]?.method).toBe('DELETE')
  unmount()

  const onState = vi.fn()
  render(
    <PlayerStatusSidebar
      session={{ session_code: 'ABCD', player_id: 'p1', player_token: 'tok1' }}
      room={baseRoom}
      onState={onState}
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'End Game' }))
  const endButtons = screen.getAllByRole('button', { name: 'End Game' })
  fireEvent.click(endButtons[endButtons.length - 1])
  await waitFor(() => expect(onState).toHaveBeenCalled())
  expect(String(fetchMock.mock.calls[1][0])).toContain('/sessions/ABCD/end')
})
