import type { Instrument, MusicalPattern } from './pattern'
import { SampleBank } from './samples'

const MAX_HIT_DURATION = 0.65

export interface PlaybackTimeline {
  startAtMs: number
  endAtMs: number
  now: () => number
}

// Each hit owns its nodes so Stop also cancels sounds already scheduled ahead.
export function scheduleInstrument(
  context: BaseAudioContext,
  output: AudioNode,
  noise: AudioBuffer,
  instrument: Instrument,
  time: number,
  pitch?: number,
  length?: number,
): () => void {
  const voices: { source: AudioScheduledSourceNode; nodes: AudioNode[] }[] = []

  function envelope(source: AudioScheduledSourceNode, nodes: AudioNode[], duration: number, level: number, start: number) {
    const gain = context.createGain()
    gain.gain.setValueAtTime(0, start)
    gain.gain.linearRampToValueAtTime(level, start + 0.003)
    gain.gain.exponentialRampToValueAtTime(0.0001, start + duration)
    nodes[nodes.length - 1].connect(gain)
    gain.connect(output)
    const voice = { source, nodes: [...nodes, gain] }
    voices.push(voice)
    source.onended = () => voice.nodes.forEach((node) => node.disconnect())
    source.start(start)
    source.stop(start + duration)
  }

  function tone(frequency: number, endFrequency: number, duration: number, type: OscillatorType, level = 0.3) {
    const oscillator = context.createOscillator()
    oscillator.type = type
    oscillator.frequency.setValueAtTime(frequency, time)
    oscillator.frequency.exponentialRampToValueAtTime(endFrequency, time + duration)
    envelope(oscillator, [oscillator], duration, level, time)
  }

  function hiss(frequency: number, duration: number, type: BiquadFilterType, start = time) {
    const source = context.createBufferSource()
    source.buffer = noise
    const filter = context.createBiquadFilter()
    filter.type = type
    filter.frequency.value = frequency
    source.connect(filter)
    envelope(source, [source, filter], duration, 0.22, start)
  }

  const frequency = pitch === undefined ? undefined : 440 * 2 ** ((pitch - 69) / 12)
  switch (instrument) {
    case 'kick': tone(150, 45, 0.35, 'sine'); break
    case 'snare':
      hiss(1200, 0.16, 'highpass')
      tone(180, 100, 0.1, 'triangle', 0.1)
      break
    case 'hihat': hiss(7000, 0.06, 'highpass'); break
    case 'clap':
      for (const offset of [0, 0.012, 0.024]) hiss(1500, 0.07, 'bandpass', time + offset)
      break
    case 'tom': tone(220, 80, 0.25, 'sine'); break
    case 'bass': tone(frequency ?? 65.41, frequency ?? 65.41, length ?? 0.3, 'triangle', 0.2); break
    case 'synth': tone(frequency ?? 261.63, frequency ?? 261.63, length ?? 0.2, 'sawtooth', 0.12); break
    case 'piano':
      tone(frequency ?? 261.63, frequency ?? 261.63, length ?? 0.6, 'sine', 0.22)
      tone(frequency === undefined ? 523.25 : frequency * 2, frequency === undefined ? 523.25 : frequency * 2, length === undefined ? 0.3 : length / 2, 'sine', 0.06)
      break
  }
  return () => voices.forEach(({ source, nodes }) => {
    source.stop()
    nodes.forEach((node) => node.disconnect())
  })
}

export class SequencerPlayer {
  private samples = new SampleBank()
  private context: AudioContext | null = null
  private noise: AudioBuffer | null = null
  private output: GainNode | null = null
  private timer: ReturnType<typeof setInterval> | null = null
  private generation = 0
  private pattern: MusicalPattern | null = null
  private recordingBuffers: AudioBuffer[] = []
  private recordingRequest: AbortController | null = null
  private initialRecordingStep = false
  private nextStep = 0
  private nextTime = 0
  private queuedSteps: { step: number; time: number }[] = []
  private hits: { endTime: number; cancel: () => void }[] = []
  private onStep: (step: number | null) => void
  private onStop: () => void
  private timeline: PlaybackTimeline | null = null
  private endTime = Infinity
  private volume = 1

  constructor(onStep: (step: number | null) => void, onStop: () => void) {
    this.onStep = onStep
    this.onStop = onStop
  }

  updatePattern(pattern: MusicalPattern) {
    this.pattern = pattern
  }

  setVolume(volume: number) {
    this.volume = Math.max(0, Math.min(1, Number.isFinite(volume) ? volume : 0))
    if (this.output) this.output.gain.value = this.context && this.context.currentTime >= this.endTime ? 0 : 0.45 * this.volume
  }

  private getAudioContext(): AudioContext {
    if (!this.context) {
      const context = new AudioContext()
      const noise = context.createBuffer(1, context.sampleRate, context.sampleRate)
      const samples = noise.getChannelData(0)
      for (let index = 0; index < samples.length; index++) samples[index] = Math.random() * 2 - 1
      const output = context.createGain()
      output.gain.value = 0.45 * this.volume
      output.connect(context.destination)
      context.onstatechange = () => {
        if (context.state !== 'running') this.stop()
      }
      this.context = context
      this.noise = noise
      this.output = output
    }
    return this.context
  }

  // Load sounds before a shared start. The audio context may still be waiting for a click.
  async prepare(): Promise<void> {
    await this.samples.preload(this.getAudioContext())
  }

  async preview(instrument: Instrument, pitch?: number): Promise<void> {
    const generation = this.generation
    const context = this.getAudioContext()
    if (context.state !== 'running') await context.resume()
    await this.samples.prepare(context, instrument, pitch)
    if (generation !== this.generation || !this.output || !this.noise) return
    if (context.state !== 'running') throw new Error('The browser could not start audio.')

    const time = context.currentTime
    this.hits = this.hits.filter((hit) => hit.endTime > time)
    this.playHit(context, this.output, this.noise, instrument, time, pitch)
  }

  private playHit(context: AudioContext, output: GainNode, noise: AudioBuffer, instrument: Instrument,
    time: number, pitch?: number, length?: number) {
    const sample = this.samples.get(instrument, pitch)
    if (!sample) {
      this.hits.push({
        endTime: time + (length ?? MAX_HIT_DURATION),
        cancel: scheduleInstrument(context, output, noise, instrument, time, pitch, length),
      })
      return
    }

    const source = context.createBufferSource()
    source.buffer = sample.buffer
    source.playbackRate.value = sample.rate
    const gain = context.createGain()
    const available = sample.buffer.duration / sample.rate
    const hold = instrument === 'piano' ? Math.min(length ?? 0.5, available) : available
    const endTime = time + Math.min(hold + 0.18, available)
    gain.gain.setValueAtTime(sample.level, time)
    if (endTime > time + hold) {
      gain.gain.setValueAtTime(sample.level, time + hold)
      gain.gain.linearRampToValueAtTime(0, endTime)
    }
    source.connect(gain)
    gain.connect(output)
    const disconnect = () => { source.disconnect(); gain.disconnect() }
    source.onended = disconnect
    source.start(time)
    source.stop(endTime)
    this.hits.push({ endTime, cancel: () => { source.stop(); disconnect() } })
  }

  async start(pattern: MusicalPattern, startStep = 0, readRecording?: (id: string, signal: AbortSignal) => Promise<Blob>, timeline?: PlaybackTimeline): Promise<boolean> {
    this.stop()
    const generation = this.generation
    if (timeline && (!Number.isFinite(timeline.startAtMs) || !Number.isFinite(timeline.endAtMs)
      || timeline.endAtMs <= timeline.startAtMs || timeline.now() >= timeline.endAtMs)) return false
    this.timeline = timeline ?? null
    this.pattern = pattern
    this.nextStep = ((Math.floor(startStep) % pattern.step_count) + pattern.step_count) % pattern.step_count
    try {
      const context = this.getAudioContext()
      await context.resume()
      if (generation !== this.generation) return false
      if (context.state !== 'running') throw new Error('The browser could not start audio. Try Play again.')
      const samples = this.samples.preload(context)
      if (pattern.recordings?.length && readRecording) {
        const request = new AbortController()
        this.recordingRequest = request
        const buffers = await Promise.all(pattern.recordings.map(async id => {
          const blob = await readRecording(id, AbortSignal.any([request.signal, AbortSignal.timeout(15000)]))
          return context.decodeAudioData(await blob.arrayBuffer())
        }))
        if (generation !== this.generation) return false
        this.recordingBuffers = buffers
      }
      await samples
      if (generation !== this.generation) return false
      this.initialRecordingStep = true
      if (this.timeline) {
        if (this.timeline.now() >= this.timeline.endAtMs) { this.stop(); return false }
        this.alignTimeline()
      } else this.nextTime = context.currentTime + 0.03
      this.tick()
      this.timer = setInterval(() => this.tick(), 25)
      return true
    } catch (error) {
      if (generation !== this.generation) return false
      this.stop()
      throw error
    }
  }

  private alignTimeline() {
    if (!this.context || !this.pattern || !this.timeline) return
    const serverNow = this.timeline.now()
    const stepMs = 60_000 / this.pattern.tempo / 4
    // Join the next common step boundary after resume/decode, not the position
    // measured before slow recording loads. Do not burst through missed beats.
    const absoluteStep = Math.max(0, Math.ceil((serverNow + 30 - this.timeline.startAtMs) / stepMs))
    this.nextStep = absoluteStep % this.pattern.step_count
    this.nextTime = this.context.currentTime + (this.timeline.startAtMs + absoluteStep * stepMs - serverNow) / 1000
    this.endTime = this.context.currentTime + (this.timeline.endAtMs - serverNow) / 1000
    this.output?.gain.cancelScheduledValues(this.context.currentTime)
    this.setVolume(this.volume)
    this.output?.gain.setValueAtTime(0, this.endTime)
    this.initialRecordingStep = true
  }

  private tick() {
    if (!this.context || !this.output || !this.noise || !this.pattern) return
    const now = this.context.currentTime
    if (this.timeline && this.timeline.now() >= this.timeline.endAtMs) { this.stop(); return }
    // Avoid a burst of old beats after a delayed timer or a sleeping device.
    if (this.nextTime < now) {
      if (this.timeline) this.alignTimeline()
      else this.nextTime = now + 0.03
    }
    while (this.nextTime < Math.min(now + 0.1, this.endTime)) {
      if (this.nextStep === 0 || this.initialRecordingStep) {
        const secondsPerStep = 60 / this.pattern.tempo / 4
        const offset = this.nextStep * secondsPerStep
        for (const buffer of this.recordingBuffers) {
          const duration = Math.min(buffer.duration - offset, (this.pattern.step_count - this.nextStep) * secondsPerStep)
          if (duration <= 0) continue
          const source = this.context.createBufferSource()
          source.buffer = buffer
          source.connect(this.output)
          source.onended = () => source.disconnect()
          source.start(this.nextTime, offset, duration)
          this.hits.push({endTime:this.nextTime+duration,cancel:()=>{source.stop();source.disconnect()}})
        }
        this.initialRecordingStep = false
      }
      for (const track of this.pattern.tracks) {
        if (track.notes?.length) {
          for (const note of track.notes.filter(note => note.start === this.nextStep)) {
            const length = note.duration * 60 / this.pattern.tempo / 4
            this.playHit(this.context, this.output, this.noise, track.instrument, this.nextTime, note.pitch, length)
          }
        } else if (track.steps[this.nextStep]) {
          this.playHit(this.context, this.output, this.noise, track.instrument, this.nextTime)
        }
      }
      this.queuedSteps.push({ step: this.nextStep, time: this.nextTime })
      this.nextTime += 60 / this.pattern.tempo / 4
      this.nextStep = (this.nextStep + 1) % this.pattern.step_count
    }
    while (this.queuedSteps.length && this.queuedSteps[0].time <= now) {
      this.onStep(this.queuedSteps.shift()!.step)
    }
    this.hits = this.hits.filter((hit) => hit.endTime > now)
  }

  stop() {
    this.generation++
    if (this.context && this.output) {
      this.output.gain.cancelScheduledValues(this.context.currentTime)
      this.output.gain.value = 0.45 * this.volume
    }
    this.recordingRequest?.abort()
    this.recordingRequest = null
    this.recordingBuffers = []
    this.timeline = null
    this.endTime = Infinity
    if (this.timer !== null) clearInterval(this.timer)
    this.timer = null
    this.hits.forEach((hit) => hit.cancel())
    this.hits = []
    this.queuedSteps = []
    this.nextStep = 0
    this.onStep(null)
    this.onStop()
  }

  dispose() {
    this.stop()
    this.output?.disconnect()
    this.output = null
    this.noise = null
    if (this.context) {
      this.context.onstatechange = null
      void this.context.close().catch(() => {})
      this.context = null
    }
  }
}
