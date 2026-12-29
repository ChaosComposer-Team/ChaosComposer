import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SequencerPlayer } from './audio'
import { createPattern, setNotes, toggleStep } from './pattern'

function audioParam() {
  return {
    value: 0,
    cancelScheduledValues: vi.fn(),
    setValueAtTime: vi.fn(),
    linearRampToValueAtTime: vi.fn(),
    exponentialRampToValueAtTime: vi.fn(),
  }
}

function sourceNode() {
  return {
    connect: vi.fn(), disconnect: vi.fn(), start: vi.fn(), stop: vi.fn(),
    frequency: audioParam(), playbackRate: audioParam(), buffer: null, onended: null,
  }
}

class FakeContext {
  static latest: FakeContext
  state = 'running'
  sampleRate = 1000
  destination = {}
  onstatechange: (() => void) | null = null
  sources: ReturnType<typeof sourceNode>[] = []
  gains: { gain: ReturnType<typeof audioParam> }[] = []
  decodeAudioData = vi.fn(async () => ({ duration: 2 }) as AudioBuffer)
  resume = vi.fn(async () => {})
  close = vi.fn(async () => {})

  constructor() { FakeContext.latest = this }
  get currentTime() { return Date.now() / 1000 }
  createBuffer() { return { getChannelData: () => new Float32Array(1000) } }
  createGain() { const gain = { connect: vi.fn(), disconnect: vi.fn(), gain: audioParam() }; this.gains.push(gain); return gain }
  createBiquadFilter() { return { connect: vi.fn(), disconnect: vi.fn(), frequency: audioParam() } }
  createOscillator() {
    const source = sourceNode()
    this.sources.push(source)
    return source
  }
  createBufferSource() { return this.createOscillator() }
}

describe('audio scheduling and lifecycle', () => {
  let player: SequencerPlayer
  let onStep = vi.fn<(step: number | null) => void>()
  let onStop = vi.fn<() => void>()

  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(0)
    vi.stubGlobal('AudioContext', FakeContext)
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false })))
    onStep = vi.fn<(step: number | null) => void>()
    onStop = vi.fn<() => void>()
    player = new SequencerPlayer(onStep, onStop)
  })

  afterEach(() => {
    player.dispose()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('resumes at the requested pattern step for pause and shared-start offsets', async () => {
    const pattern = toggleStep(createPattern(), 'kick', 8)
    await player.start(pattern, 8)
    expect(FakeContext.latest.sources).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(60)
    expect(onStep).toHaveBeenCalledWith(8)
  })

  it('plays one instrument immediately without starting the transport', async () => {
    await player.preview('snare')

    expect(FakeContext.latest.sources).toHaveLength(2)
    for (const source of FakeContext.latest.sources) expect(source.start).toHaveBeenCalledWith(0)
    expect(onStep).not.toHaveBeenCalled()
    expect(vi.getTimerCount()).toBe(0)
    player.stop()
    for (const source of FakeContext.latest.sources) expect(source.stop).toHaveBeenLastCalledWith()
  })

  it('discards a pending preview if the player is disposed before audio resumes', async () => {
    await player.preview('kick')
    const context = FakeContext.latest
    context.state = 'suspended'
    let resume!: () => void
    context.resume.mockImplementationOnce(() => new Promise<void>((resolve) => { resume = resolve }))

    const preview = player.preview('snare')
    player.dispose()
    context.state = 'running'
    resume()
    await preview

    expect(context.sources).toHaveLength(1)
    expect(context.close).toHaveBeenCalledOnce()
  })

  it('plays bundled piano and drum buffers for previews and loop playback', async () => {
    const decoded = { duration: 1 } as AudioBuffer
    class SampleContext extends FakeContext {
      decodeAudioData = vi.fn(async () => decoded)
    }
    vi.stubGlobal('AudioContext', SampleContext)
    const fetchSample = vi.fn<(url: string) => Promise<Pick<Response, 'ok' | 'arrayBuffer'>>>(async () => ({
      ok: true,
      arrayBuffer: async () => new ArrayBuffer(1),
    }))
    vi.stubGlobal('fetch', fetchSample)

    await player.preview('piano', 62)
    const context = FakeContext.latest
    expect(fetchSample.mock.calls[0][0]).toMatch(/samples\/piano\/C4\.mp3$/)
    expect(context.sources[0].buffer).toBe(decoded)
    expect(context.sources[0].playbackRate.value).toBeCloseTo(2 ** (2 / 12))

    const pattern = setNotes(toggleStep(createPattern(), 'kick', 0), 'piano', [{ pitch: 62, start: 0, duration: 2 }])
    await player.start(pattern)
    expect(fetchSample.mock.calls.filter(([url]) => url.endsWith('/piano/C4.mp3'))).toHaveLength(1)
    expect(fetchSample.mock.calls.some(([url]) => url.endsWith('/drums/kick.wav'))).toBe(true)
    expect(context.sources.slice(1).map(source => source.buffer)).toEqual([decoded, decoded])
    expect(context.sources[2].stop.mock.calls[0][0]).toBeCloseTo(0.03 + 0.25 + 0.18)
    player.stop()
    expect(context.sources[2].stop).toHaveBeenLastCalledWith()
  })

  it('schedules sixteenth notes against the audio clock and loops after 16 steps', async () => {
    const pattern = toggleStep(toggleStep(createPattern(), 'kick', 0), 'kick', 4)
    await player.start(pattern)
    vi.advanceTimersByTime(2050)
    const times = FakeContext.latest.sources.map((source) => source.start.mock.calls[0][0])
    expect(times).toEqual([0.03, 0.53, 2.0300000000000002])
    expect(onStep.mock.calls.filter(([step]) => step !== null).map(([step]) => step)).toEqual([
      0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 0,
    ])
  })

  it('applies edits and tempo changes to upcoming steps without restarting', async () => {
    let pattern = toggleStep(createPattern(), 'kick', 0)
    await player.start(pattern)
    pattern = toggleStep({ ...pattern, tempo: 240 }, 'snare', 1)
    player.updatePattern(pattern)
    vi.advanceTimersByTime(250)
    const times = FakeContext.latest.sources.map((source) => source.start.mock.calls[0][0])
    expect(times).toEqual([0.03, 0.155, 0.155])
    expect(onStep).toHaveBeenLastCalledWith(2)
  })

  it('cancels queued voices, removes timers and restarts from step 1', async () => {
    const pattern = toggleStep(createPattern(), 'kick', 0)
    await player.start(pattern)
    const first = FakeContext.latest.sources[0]
    player.stop()
    expect(first.stop).toHaveBeenLastCalledWith()
    expect(first.disconnect).toHaveBeenCalled()
    expect(vi.getTimerCount()).toBe(0)
    expect(onStep).toHaveBeenLastCalledWith(null)
    await player.start(pattern)
    vi.advanceTimersByTime(50)
    expect(onStep).toHaveBeenLastCalledWith(0)
    expect(vi.getTimerCount()).toBe(1)
  })

  it('does not restart after Stop while audio permission is pending', async () => {
    await player.start(createPattern())
    let resume!: () => void
    FakeContext.latest.resume.mockImplementationOnce(() => new Promise<void>((resolve) => { resume = resolve }))
    const startup = player.start(toggleStep(createPattern(), 'kick', 0))
    player.stop()
    resume()
    expect(await startup).toBe(false)
    expect(FakeContext.latest.sources).toHaveLength(0)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('keeps note edits made while audio is resuming', async () => {
    await player.start(createPattern())
    let resume!: () => void
    FakeContext.latest.resume.mockImplementationOnce(() => new Promise<void>((resolve) => { resume = resolve }))
    const startup = player.start(createPattern())
    player.updatePattern(toggleStep(createPattern(), 'kick', 0))
    resume()
    expect(await startup).toBe(true)
    expect(FakeContext.latest.sources).toHaveLength(1)
  })

  it('skips missed time instead of playing a burst of overdue notes', async () => {
    const pattern = createPattern()
    pattern.tracks[0].steps.fill(true)
    await player.start(pattern)
    vi.setSystemTime(10000)
    vi.advanceTimersByTime(25)
    expect(FakeContext.latest.sources).toHaveLength(2)
    expect(FakeContext.latest.sources[1].start.mock.calls[0][0]).toBeCloseTo(10.055)
  })

  it('stops on browser audio interruption and closes on disposal', async () => {
    await player.start(createPattern())
    const context = FakeContext.latest
    context.state = 'suspended'
    context.onstatechange?.()
    expect(onStop).toHaveBeenCalled()
    expect(vi.getTimerCount()).toBe(0)
    player.dispose()
    expect(context.close).toHaveBeenCalledOnce()
  })

  it('schedules a future shared start and stops at the listening deadline', async () => {
    const pattern = toggleStep(createPattern(), 'kick', 0)
    await player.start(pattern, 0, undefined, {startAtMs:1000,endAtMs:3000,now:Date.now})
    expect(FakeContext.latest.sources).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(950)
    expect(FakeContext.latest.sources[0].start).toHaveBeenCalledWith(1)
    expect(FakeContext.latest.gains[0].gain.setValueAtTime).toHaveBeenCalledWith(0, 3)
    await vi.advanceTimersByTimeAsync(2050)
    expect(vi.getTimerCount()).toBe(0)
    expect(onStep).toHaveBeenLastCalledWith(null)
  })

  it('joins the correct step despite a large browser wall-clock difference', async () => {
    vi.setSystemTime(100_000)
    const pattern = createPattern(); pattern.tracks[0].steps.fill(true)
    await player.start(pattern, 0, undefined, {startAtMs:0,endAtMs:5000,now:()=>1050})
    const scheduled = FakeContext.latest.sources[0].start.mock.calls[0][0]
    expect(scheduled).toBeCloseTo(100.075)
    // The shared equivalent of the audio-clock deadline is the same 1125 ms
    // boundary whether this device's wall clock is ahead or behind.
    expect(1050 + (scheduled - 100) * 1000).toBeCloseTo(1125)
  })

  it('recomputes shared recording seek after slow fetch/decode and cancels stale loading', async () => {
    const pattern = {...createPattern(),recordings:['recording-id']}
    let resolve!: (blob: Blob) => void
    const read = vi.fn(() => new Promise<Blob>(done => { resolve = done }))
    const startup = player.start(pattern, 0, read, {startAtMs:0,endAtMs:5000,now:Date.now})
    await Promise.resolve()
    vi.setSystemTime(875)
    resolve(new Blob(['user supplied recording']))
    expect(await startup).toBe(true)
    await vi.advanceTimersByTimeAsync(50)
    expect(FakeContext.latest.sources[0].start).toHaveBeenCalledWith(1, 1, 1)
    const next = player.start(pattern, 0, read, {startAtMs:0,endAtMs:5000,now:Date.now})
    await Promise.resolve()
    player.stop()
    resolve(new Blob(['outdated recording']))
    expect(await next).toBe(false)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('does not autoplay an expired occurrence and keeps volume changes local', async () => {
    expect(await player.start(createPattern(), 0, undefined, {startAtMs:0,endAtMs:1000,now:()=>1000})).toBe(false)
    expect(vi.getTimerCount()).toBe(0)
    await player.start(createPattern())
    player.setVolume(0.25)
    expect(FakeContext.latest.gains[0].gain.value).toBeCloseTo(0.1125)
    player.setVolume(0)
    expect(FakeContext.latest.gains[0].gain.value).toBe(0)
  })
})

it('schedules pitched chords with individual frequencies and lengths', async () => {
  vi.stubGlobal('AudioContext', FakeContext)
  vi.useFakeTimers()
  vi.setSystemTime(0)
  const player = new SequencerPlayer(() => {}, () => {})
  try {
    const pattern = createPattern()
    pattern.schema_version = '2.0'
    pattern.tracks = [{instrument:'synth', steps:[true,...Array(15).fill(false)], notes:[
      {pitch:69,start:0,duration:4}, {pitch:81,start:0,duration:2},
    ]}]
    await player.start(pattern)
    const sources = FakeContext.latest.sources
    expect(sources).toHaveLength(2)
    expect(sources[0].frequency.setValueAtTime).toHaveBeenCalledWith(440, 0.03)
    expect(sources[1].frequency.setValueAtTime).toHaveBeenCalledWith(880, 0.03)
    expect(sources[0].stop).toHaveBeenCalledWith(0.53)
    expect(sources[1].stop).toHaveBeenCalledWith(0.28)
  } finally { player.dispose(); vi.useRealTimers(); vi.unstubAllGlobals() }
})

it('plays every melodic instrument and octave together, whichever one is being edited', async () => {
  vi.stubGlobal('AudioContext', FakeContext)
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false })))
  vi.useFakeTimers()
  vi.setSystemTime(0)
  const player = new SequencerPlayer(() => {}, () => {})
  try {
    let pattern = setNotes(createPattern(), 'bass', [{ pitch: 33, start: 0, duration: 4 }])
    pattern = setNotes(pattern, 'synth', [{ pitch: 69, start: 0, duration: 4 }])
    pattern = setNotes(pattern, 'piano', [{ pitch: 57, start: 0, duration: 4 }, { pitch: 93, start: 0, duration: 4 }])
    await player.start(pattern)
    const pitches = FakeContext.latest.sources.map(source => source.frequency.setValueAtTime.mock.calls[0])
    // The piano voice adds one quieter octave above each note.
    expect(pitches).toEqual([[55, 0.03], [440, 0.03], [220, 0.03], [440, 0.03], [1760, 0.03], [3520, 0.03]])
  } finally { player.dispose(); vi.useRealTimers(); vi.unstubAllGlobals() }
})

it('plays all four bars in order at the right tempo before it loops', async () => {
  vi.stubGlobal('AudioContext', FakeContext)
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false })))
  vi.useFakeTimers()
  vi.setSystemTime(0)
  const steps: (number | null)[] = []
  const player = new SequencerPlayer(step => { if (step !== null) steps.push(step) }, () => {})
  try {
    // One note crosses from bar 1 to bar 2, and one starts on the very last step.
    const pattern = setNotes({ ...createPattern(4), tempo: 240 }, 'synth', [{ pitch: 69, start: 14, duration: 6 }, { pitch: 81, start: 63, duration: 1 }])
    await player.start(pattern)
    await vi.advanceTimersByTimeAsync(64 * 62.5 + 100)
    expect(steps.slice(0, 66)).toEqual([...Array(64).keys(), 0, 1])
    const [crossing, last] = FakeContext.latest.sources
    expect(crossing.start.mock.calls[0][0]).toBeCloseTo(0.03 + 14 * 0.0625)
    expect(crossing.stop.mock.calls[0][0]).toBeCloseTo(0.03 + 20 * 0.0625)
    expect(last.start.mock.calls[0][0]).toBeCloseTo(0.03 + 63 * 0.0625)
  } finally { player.dispose(); vi.useRealTimers(); vi.unstubAllGlobals() }
})

it('joins a shared four-bar occurrence in the bar that the room is hearing', async () => {
  vi.stubGlobal('AudioContext', FakeContext)
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false })))
  vi.useFakeTimers()
  vi.setSystemTime(0)
  const onStep = vi.fn<(step: number | null) => void>()
  const player = new SequencerPlayer(onStep, () => {})
  try {
    // 125 ms for each step: 5 seconds after the start is step 40, in bar 3.
    await player.start(createPattern(4), 0, undefined, { startAtMs: -5000, endAtMs: 20000, now: () => Date.now() })
    await vi.advanceTimersByTimeAsync(200)
    expect(onStep.mock.calls.find(([step]) => step !== null)![0]).toBe(41)
  } finally { player.dispose(); vi.useRealTimers(); vi.unstubAllGlobals() }
})
