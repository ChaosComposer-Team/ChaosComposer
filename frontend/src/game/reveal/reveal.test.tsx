// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPattern } from '../../sequencer/pattern'
import type { MusicalPattern } from '../../sequencer/pattern'
import type { AudioPreferences } from '../CompositionPlayer'
import type { ChainStory, EndgameState, MusicVersion, RevealStage } from '../endgameTypes'
import { ChainExplorer } from './ChainExplorer'
import { RevealTheatre } from './RevealTheatre'
import { pitchName } from '../../sequencer/pitch'
import { describeScore, scoreRows } from './score'
import { ScoreView } from './ScoreView'
import { loopPosition, stageAt, stepOf } from './timeline'

const engine = vi.hoisted(() => ({ start: vi.fn(async () => true), stop: vi.fn(), volume: vi.fn() }))
vi.mock('../../sequencer/audio', () => ({ SequencerPlayer: class {
  start = engine.start
  stop = engine.stop
  setVolume = engine.volume
  prepare = async () => {}
  dispose() {}
} }))

const T0 = Date.parse('2026-01-01T12:00:00Z')
const at = (seconds: number) => new Date(T0 + seconds * 1000).toISOString()
const session = { session_code: 'K7QX', player_id: 'p2', player_token: 'private-token' }
const host = { ...session, player_id: 'p1' }
const sound: AudioPreferences = { enabled: true, volume: 1, muted: false }

function music(kicks: number[], tempo: number, notes: { pitch: number; start: number; duration: number }[] = []): MusicalPattern {
  const pattern = createPattern()
  return { ...pattern, schema_version: '2.0', tempo, tracks: pattern.tracks.map(track => ({
    ...track, notes: track.instrument === 'piano' ? notes : [],
    steps: track.steps.map((_, step) => track.instrument === 'kick' ? kicks.includes(step)
      : track.instrument === 'piano' && notes.some(note => note.start === step)),
  })) }
}

const versions: MusicVersion[] = [
  { version_id: 'v1', round: 1, player_id: 'p1', player_name: 'Earl', automatically_generated: false,
    pattern: music([0, 8], 100, [{ pitch: 60, start: 0, duration: 2 }, { pitch: 64, start: 4, duration: 2 }]),
    evolution: { status: 'first', chips: [{ kind: 'neutral', text: '100 BPM' }], facts: [], changes: null,
      summary: 'Started with kick and piano', commentary: 'Earl lays down two kicks.', musical_change: '', source: 'measured' } },
  { version_id: 'v2', round: 2, player_id: 'p2', player_name: 'Paul', automatically_generated: false,
    pattern: music([0, 4], 120, [{ pitch: 60, start: 0, duration: 4 }]),
    evolution: { status: 'changed', facts: [], source: 'ai', summary: 'Pushed the kick forward', commentary: 'Paul shoves the kick forward.', musical_change: 'The kick moves to beat two.',
      chips: [{ kind: 'tempo', text: '100 → 120 BPM' }, { kind: 'added', text: '+1 added' }],
      changes: { added: [{ instrument: 'kick', pitch: null, start: 4, duration: null }],
        removed: [{ instrument: 'kick', pitch: null, start: 8, duration: null }, { instrument: 'piano', pitch: 64, start: 4, duration: 2 }],
        resized: [{ instrument: 'piano', pitch: 60, start: 0, duration: 4, previous_duration: 2 }] } } },
]
const story: ChainStory = {
  tagline: 'Two kicks and a push', turning_point_version: 2, turning_point: 'The kick moved.',
  survivor: 'One low piano note.', feel: null, prompt_reflection: null, source: 'ai', survivors: 1,
  origins: [{ instrument: 'kick', pitch: null, start: 0, version: 1 }, { instrument: 'kick', pitch: null, start: 4, version: 2 },
    { instrument: 'piano', pitch: 60, start: 0, version: 1 }],
}
const stages: RevealStage[] = [
  { index: 0, kind: 'intro', start_at: at(0), play_at: null, end_at: at(5) },
  { index: 1, kind: 'version', version: 1, round: 1, player_id: 'p1', player_name: 'Earl', start_at: at(5), play_at: at(6), end_at: at(12) },
  { index: 2, kind: 'version', version: 2, round: 2, player_id: 'p2', player_name: 'Paul', start_at: at(12), play_at: at(13), end_at: at(20) },
  { index: 3, kind: 'finale', version: 2, start_at: at(20), play_at: at(22), end_at: at(35) },
] as RevealStage[]

const timeline = { revision: 1, stage_index: 0, stages }

function stateWith(released: number, extra: Partial<EndgameState['chain']> = {}): EndgameState {
  return {
    room: { session_code: 'K7QX', status: 'prompt_reveal', state_version: 9, current_round: 2, total_rounds: 2, max_players: 6,
      round_deadline: at(35), prompted_player_ids: [], submitted_player_ids: [],
      players: ['Earl', 'Paul'].map((name, index) => ({ player_id: `p${index + 1}`, name, is_host: index === 0, is_ready: true })) },
    stage: 'prompt_reveal', chain_index: 0, chain_count: 2, ai_evaluation: null, reveal: timeline,
    chain: { chain_id: 'chain_1', pattern: versions[1].pattern, versions: versions.slice(0, released), ...extra },
  } as EndgameState
}

let now = T0
const serverNow = () => now
const submit = vi.fn(async () => true)
const refresh = vi.fn()
const onAudio = vi.fn()
function theatre(state: EndgameState, { player = session, preferences = sound, paused = false } = {}) {
  return <RevealTheatre state={state} session={player} busy={false} submit={submit} serverNow={serverNow} paused={paused} audioPreferences={preferences}
    onAudioPreferences={onAudio} refresh={refresh} promptCredit="Dreamed up by Earl" />
}
const comment = () => document.querySelector('.reveal-comment blockquote')?.textContent
async function tick(milliseconds: number) {
  now += milliseconds
  await act(async () => { vi.advanceTimersByTime(milliseconds) })
}

beforeEach(() => { vi.clearAllMocks(); engine.start.mockReset().mockResolvedValue(true); vi.useFakeTimers(); now = T0 })
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals() })

describe('shared timeline', () => {
  it('finds the stage and the step from the server clock alone', () => {
    expect([-1, 0, 5, 12, 19.9, 20, 99].map(second => stageAt(timeline, T0 + second * 1000))).toEqual([0, 0, 1, 2, 2, 3, 3])
    // 120 BPM is a two second bar, so each step takes 125 ms.
    expect(loopPosition(stages[2], 120, T0 + 12_500)).toBeNull()
    expect([13_000, 13_125, 14_999, 15_000].map(ms => stepOf(loopPosition(stages[2], 120, T0 + ms)))).toEqual([0, 1, 15, 0])
    expect(loopPosition(stages[2], 120, T0 + 20_000)).toBeNull()
  })
})

describe('score rows', () => {
  it('marks added, removed, resized and kept notes from the measured changes', () => {
    const rows = scoreRows(versions[1], { changes: true })
    expect(rows.map(row => row.instrument)).toEqual(['kick', 'piano'])
    expect(rows[0].notes.map(note => [note.start, note.state])).toEqual([[0, 'kept'], [4, 'added'], [8, 'removed']])
    expect(rows[1].notes.map(note => [note.pitch, note.state, note.previousDuration])).toEqual([[60, 'resized', 2], [64, 'removed', undefined]])
    expect(rows[1].low).toBeLessThanOrEqual(60)
    expect(rows[1].high).toBeGreaterThanOrEqual(64)
  })

  it('describes only the notes that really play', () => {
    expect(pitchName(60)).toBe('C4')
    expect(describeScore(scoreRows(versions[1], { changes: true }), 120)).toBe('One bar at 120 BPM. Kick on steps 1, 5. Piano: C4 at step 1.')
    expect(describeScore([], 90)).toBe('Silent bar at 90 BPM.')
  })

  it('follows and describes every bar of a longer version', () => {
    const pattern = { ...createPattern(3), schema_version: '2.0' as const, tracks: createPattern(3).tracks.map(track => ({ ...track, notes: [],
      steps: track.steps.map((_, step) => track.instrument === 'kick' && [0, 4, 40].includes(step)) })) }
    const rows = scoreRows({ ...versions[0], pattern })
    expect(describeScore(rows, 120, 3)).toBe('3 bars at 120 BPM. Kick on bar 1 steps 1, 5; bar 3 step 9.')
    const { container } = render(<ScoreView rows={rows} tempo={120} bars={3} step={40} />)
    expect(container.querySelectorAll('.score-cell')).toHaveLength(48)
    expect(container.querySelectorAll('.score-cell.is-kept')).toHaveLength(3)
    expect(screen.getByText('Bar 3').className).toBe('is-playing')
    // 6 seconds for each play at 120 BPM.
    const stage = { play_at: at(0), end_at: at(12) }
    expect([0, 2000, 5999, 6000].map(ms => stepOf(loopPosition(stage, 120, T0 + ms, 48), 48))).toEqual([0, 16, 47, 0])
  })

  it('labels each final note with the version it came from', () => {
    expect(scoreRows(versions[1], { story }).flatMap(row => row.notes.map(note => note.origin))).toEqual([1, 2, 1])
  })
})

describe('shared reveal', () => {
  it('moves through every stage in order and plays each saved version on the shared clock', async () => {
    const view = render(theatre(stateWith(0)))
    expect(screen.getByRole('heading', { name: 'How did we get here?' })).toBeTruthy()
    expect(engine.start).not.toHaveBeenCalled()

    await tick(5100); view.rerender(theatre(stateWith(1))); await tick(50)
    expect(comment()).toBe('Earl lays down two kicks.')
    expect(engine.start).toHaveBeenLastCalledWith(expect.objectContaining({ tempo: 100 }), 0, undefined,
      expect.objectContaining({ startAtMs: T0 + 6000, endAtMs: T0 + 12_000 }))

    await tick(7000); view.rerender(theatre(stateWith(2))); await tick(50)
    expect(comment()).toBe('Paul shoves the kick forward.')
    expect(screen.getByText('✦ AI host, reading the score')).toBeTruthy()
    expect(engine.stop).toHaveBeenCalled()
    expect(engine.start).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('region', { name: 'Original prompt' })).toBeNull()

    await tick(8000)
    view.rerender(theatre(stateWith(2, { original_prompt: 'A sleepy robot', evolution: { status: 'ready', story } }))); await tick(50)
    expect(within(screen.getByRole('region', { name: 'Original prompt' })).getByText('“A sleepy robot”')).toBeTruthy()
    expect(screen.getByText('Two kicks and a push')).toBeTruthy()
    expect(within(screen.getByLabelText('Whose notes are in the final version')).getByText('2 of 3')).toBeTruthy()
    expect(within(screen.getByRole('list', { name: 'Who did what' })).getAllByRole('listitem').map(item => item.querySelector('span:last-of-type')?.textContent))
      .toEqual(['Earl Started with kick and piano', 'Paul Pushed the kick forward'])
    expect(screen.queryByText('One low piano note.')).toBeNull() // Details belong to the results.
    expect(engine.start).toHaveBeenCalledTimes(3)
  })

  it('does not restart the music when a poll returns the same version again', async () => {
    now = T0 + 7000
    const view = render(theatre(stateWith(1)))
    await tick(50)
    view.rerender(theatre(structuredClone(stateWith(1)))); await tick(50)
    expect(engine.start).toHaveBeenCalledOnce()
  })

  it('stops the music while the host holds the timer', async () => {
    now = T0 + 7000
    const view = render(theatre(stateWith(1)))
    await tick(50)
    engine.stop.mockClear()
    view.rerender(theatre(stateWith(1), { paused: true })); await tick(50)
    expect(engine.stop).toHaveBeenCalled()
    expect(engine.start).toHaveBeenCalledOnce()
    view.rerender(theatre(stateWith(1))); await tick(50)
    expect(engine.start).toHaveBeenCalledTimes(2)
  })

  it('asks again until late data arrives and shows who is next meanwhile', async () => {
    now = T0 + 12_000
    const view = render(theatre(stateWith(1)))
    expect(screen.getByText('Up next')).toBeTruthy()
    expect(engine.start).not.toHaveBeenCalled()
    await tick(130); expect(refresh).toHaveBeenCalledTimes(1)
    await tick(900); expect(refresh).toHaveBeenCalledTimes(3)
    view.rerender(theatre(stateWith(2))); await tick(2000)
    expect(refresh).toHaveBeenCalledTimes(3)
    expect(comment()).toBe('Paul shoves the kick forward.')
  })

  it('gives only the host controls, tied to the stage on screen', async () => {
    now = T0 + 7000
    const view = render(theatre(stateWith(1)))
    expect(screen.queryByRole('button', { name: /Next|Skip/ })).toBeNull()
    view.rerender(theatre(stateWith(1), { player: host }))
    fireEvent.click(screen.getByRole('button', { name: 'Next →' }))
    expect(submit).toHaveBeenLastCalledWith('reveal_next', { reveal_index: 1 })
    fireEvent.click(screen.getByRole('button', { name: 'Skip to voting' }))
    expect(submit).toHaveBeenLastCalledWith('reveal_skip')
  })

  it('runs without sound until the player asks for it, and can be muted', async () => {
    now = T0 + 7000
    const view = render(theatre(stateWith(1), { preferences: { ...sound, enabled: false } }))
    await tick(50)
    expect(engine.start).not.toHaveBeenCalled()
    expect(comment()).toBe('Earl lays down two kicks.')
    fireEvent.click(screen.getByRole('button', { name: /Turn on sound/ }))
    expect(onAudio).toHaveBeenLastCalledWith({ enabled: true, volume: 1, muted: false })
    view.rerender(theatre(stateWith(1), { preferences: { ...sound, muted: true } }))
    expect(engine.volume).toHaveBeenLastCalledWith(0)
    expect(screen.getByRole('button', { name: 'Unmute' }).getAttribute('aria-pressed')).toBe('true')
  })

  it('keeps going when the browser cannot play a version, then tries the next one', async () => {
    engine.start.mockRejectedValueOnce(new Error('blocked'))
    now = T0 + 7000
    const view = render(theatre(stateWith(1)))
    await tick(50)
    expect(screen.getByText(/No sound for this version/)).toBeTruthy()
    now = T0 + 13_000
    view.rerender(theatre(stateWith(2))); await tick(50)
    expect(screen.queryByText(/No sound for this version/)).toBeNull()
    expect(engine.start).toHaveBeenCalledTimes(2)
  })
})

describe('individual replay', () => {
  const explorer = (chain = { ...stateWith(2).chain!, evolution: { status: 'ready' as const, story } }) =>
    <ChainExplorer state={stateWith(2)} chain={chain} session={session} />

  it('browses versions locally without contacting the room', async () => {
    const network = vi.fn(); vi.stubGlobal('fetch', network)
    render(explorer())
    expect(screen.getByText('Two kicks and a push')).toBeTruthy()
    const first = screen.getByRole('button', { name: /Version 1/ })
    fireEvent.click(first)
    expect(first.getAttribute('aria-pressed')).toBe('true')
    expect(comment()).toBe('Earl lays down two kicks.')
    expect(screen.queryByText('Two kicks and a push')).toBeNull()
    fireEvent.click(first)
    expect(screen.getByText('Two kicks and a push')).toBeTruthy()
    expect(network).not.toHaveBeenCalled()
  })

  it('still works for a game saved without evolution data', () => {
    render(explorer({ ...stateWith(2).chain!, versions: versions.map(version => ({ ...version, evolution: undefined })) } as never))
    fireEvent.click(screen.getByRole('button', { name: /Version 2/ }))
    expect(comment()).toBeUndefined()
    expect(screen.getByRole('heading', { name: 'Version 2 · Paul' })).toBeTruthy()
  })
})
