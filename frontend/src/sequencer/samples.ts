import type { Instrument } from './pattern'

const pianoNotes = [
  [21, 'A0'], [24, 'C1'], [30, 'Fs1'], [36, 'C2'], [42, 'Fs2'],
  [48, 'C3'], [54, 'Fs3'], [60, 'C4'], [66, 'Fs4'], [72, 'C5'],
  [78, 'Fs5'], [84, 'C6'], [90, 'Fs6'], [96, 'C7'], [102, 'Fs7'], [108, 'C8'],
] as const

const drumLevels = {
  kick: 0.65, snare: 0.5, hihat: 0.28, clap: 0.45, tom: 0.5,
} as const

function pianoPath(name: string) {
  return `piano/${name}.mp3`
}

function drumPath(instrument: string) {
  return `drums/${instrument}.wav`
}

const paths = [...pianoNotes.map(([, name]) => pianoPath(name)), ...Object.keys(drumLevels).map(drumPath)]

function voiceFor(instrument: Instrument, pitch = 60) {
  if (instrument === 'piano') {
    const [root, name] = pianoNotes.reduce((nearest, note) =>
      Math.abs(note[0] - pitch) < Math.abs(nearest[0] - pitch) ? note : nearest)
    return { path: pianoPath(name), rate: 2 ** ((pitch - root) / 12), level: 0.38 }
  }
  if (instrument === 'bass' || instrument === 'synth') return undefined
  return { path: drumPath(instrument), rate: 1, level: drumLevels[instrument] }
}

export class SampleBank {
  private buffers = new Map<string, AudioBuffer>()
  private pending = new Map<string, Promise<void>>()

  private load(context: BaseAudioContext, path: string): Promise<void> {
    if (this.buffers.has(path) || typeof context.decodeAudioData !== 'function') return Promise.resolve()
    const pending = this.pending.get(path)
    if (pending) return pending

    const request = fetch(`${import.meta.env.BASE_URL}samples/${path}`, { signal: AbortSignal.timeout(4000) })
      .then(response => {
        if (!response.ok) throw new Error(`Sample request failed: ${response.status}`)
        return response.arrayBuffer()
      })
      .then(bytes => context.decodeAudioData(bytes))
      .then(buffer => { this.buffers.set(path, buffer) })
      // Keep the synthesized voice available if an asset fails to load.
      .catch(() => {})
      .finally(() => { this.pending.delete(path) })
    this.pending.set(path, request)
    return request
  }

  preload(context: BaseAudioContext) {
    return Promise.all(paths.map(path => this.load(context, path)))
  }

  async prepare(context: BaseAudioContext, instrument: Instrument, pitch?: number) {
    const voice = voiceFor(instrument, pitch)
    if (voice) await this.load(context, voice.path)
  }

  get(instrument: Instrument, pitch?: number) {
    const voice = voiceFor(instrument, pitch)
    if (!voice) return undefined
    const buffer = this.buffers.get(voice.path)
    return buffer && { buffer, rate: voice.rate, level: voice.level }
  }
}
