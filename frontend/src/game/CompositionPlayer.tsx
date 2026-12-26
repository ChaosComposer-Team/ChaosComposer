import { useCallback, useEffect, useRef, useState } from 'react'
import { GameApi } from './api'
import type { PlayerSession } from './api'
import { SequencerPlayer } from '../sequencer/audio'
import { INSTRUMENTS, parsePattern } from '../sequencer/pattern'
import type { MusicalPattern } from '../sequencer/pattern'

export default function CompositionPlayer({ pattern, sharedStart, session, chainId, apiBaseUrl, label = 'Final composition' }: {
  pattern: MusicalPattern; sharedStart?: string | null; label?: string; session?: PlayerSession; chainId?: string; apiBaseUrl?: string
}) {
  const player = useRef<SequencerPlayer | null>(null)
  const resumeStep = useRef(0)
  const [step, setStep] = useState<number | null>(null)
  const [playing, setPlaying] = useState(false)
  const [enabled, setEnabled] = useState(false)
  const [error, setError] = useState('')
  const seenStart = useRef<string | null>(null)
  const signature = JSON.stringify(pattern)
  const readRecording = useCallback((id: string, signal: AbortSignal) => {
    if (!session || !chainId) return Promise.reject(new Error('Recording context unavailable.'))
    return new GameApi(session,apiBaseUrl).getRecording(chainId,id,signal)
  },[session,chainId,apiBaseUrl])

  useEffect(() => {
    const audio = new SequencerPlayer(setStep, () => setPlaying(false))
    player.current = audio
    resumeStep.current = 0
    return () => { player.current = null; audio.dispose() }
  }, [signature])

  useEffect(() => {
    if (!enabled || !sharedStart || seenStart.current === sharedStart) return
    seenStart.current = sharedStart
    const saved = parsePattern(signature)
    const elapsed = Math.max(0, Date.now() - Date.parse(sharedStart)) / 1000
    const offset = Math.floor(elapsed / (60 / saved.tempo / 4)) % 16
    let active = true
    void (saved.recordings?.length ? player.current?.start(saved, offset, readRecording) : player.current?.start(saved, offset))?.then(started => { if (active) setPlaying(started) })
      .catch(() => { if (active) setError('Tap Play to enable browser audio.') })
    return () => { active = false }
  }, [enabled, sharedStart, signature, readRecording])

  async function play(replay = false) {
    setError('')
    try {
      // This user gesture unlocks Web Audio; future shared starts can then play.
      if (sharedStart) seenStart.current = sharedStart
      const offset = replay ? 0 : resumeStep.current
      const started = await (pattern.recordings?.length ? player.current?.start(pattern, offset, readRecording) : player.current?.start(pattern, offset))
      if (started) { setPlaying(true); setEnabled(true) }
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Audio could not start. Try Play again.') }
  }

  function pause() {
    resumeStep.current = step === null ? 0 : (step + 1) % 16
    player.current?.stop()
  }

  return <section className="ending-player" aria-label={label}>
    <div className="ending-player-top"><span className="ending-disc" aria-hidden="true">♫</span>
      <div><h2>{label}</h2><span>{pattern.tempo} BPM · 16 steps · {pattern.tracks.length} instruments</span></div>
      <span className="ending-local">Local playback</span>
    </div>
    <div className="ending-pattern" role="img" aria-label={`Musical pattern with ${pattern.tracks.length} instrument rows`}>
      {pattern.tracks.map(track => <div className="ending-pattern-row" key={track.instrument}>
        <span>{INSTRUMENTS[track.instrument]}</span>
        <div>{track.steps.map((active, index) => <i key={index}
          className={`${active ? 'is-note' : ''} ${index === step ? 'is-playing' : ''}`} />)}</div>
      </div>)}
    </div>
    <progress max={16} value={step === null ? 0 : step + 1} aria-label="Audio progress" />
    <div className="ending-player-controls">
      <button className="arcade-primary" onClick={() => playing ? pause() : void play()}>
        {playing ? 'Ⅱ Pause' : enabled ? '▶ Play' : '▶ Enable audio & play'}
      </button>
      <button className="arcade-secondary" onClick={() => void play(true)}>↻ Replay</button>
      <span>{playing ? 'Playing loop' : 'Ready to listen'}</span>
    </div>
    {error && <p role="alert">{error}</p>}
  </section>
}
