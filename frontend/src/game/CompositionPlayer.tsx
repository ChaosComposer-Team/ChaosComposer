import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { GameApi } from './api'
import type { PlayerSession } from './api'
import { SequencerPlayer } from '../sequencer/audio'
import { barCount, barsText, INSTRUMENTS, parsePattern } from '../sequencer/pattern'
import type { MusicalPattern } from '../sequencer/pattern'
import { scoreRows } from './reveal/score'
import { ScoreView } from './reveal/ScoreView'
import './reveal/reveal.css'

export type AudioPreferences = { enabled: boolean; volume: number; muted: boolean }

export default function CompositionPlayer({ pattern, sharedStart, sharedEnd, serverNow = Date.now, matchId, audioPreferences, onAudioPreferences,
  session, chainId, apiBaseUrl, label = 'Final composition', renderScore }: {
  pattern: MusicalPattern; sharedStart?: string | null; sharedEnd?: string | null; serverNow?: () => number; matchId?: string
  audioPreferences?: AudioPreferences; onAudioPreferences?: (preferences: AudioPreferences) => void
  label?: string; session?: PlayerSession; chainId?: string; apiBaseUrl?: string
  renderScore?: (step: number | null) => ReactNode
}) {
  const player = useRef<SequencerPlayer | null>(null)
  const resumeStep = useRef(0)
  const [step, setStep] = useState<number | null>(null)
  const [playing, setPlaying] = useState(false)
  const [localPreferences, setLocalPreferences] = useState<AudioPreferences>({ enabled: false, volume: 1, muted: false })
  const preferences = audioPreferences ?? localPreferences
  const [loadingFor, setLoadingFor] = useState<string | null>(null)
  const [error, setError] = useState('')
  const seenStart = useRef<string | null>(null)
  const operation = useRef(0)
  const starting = useRef(false)
  const invalidate = useCallback(() => { operation.current++; starting.current = false }, [])
  const signature = JSON.stringify(pattern)
  const occurrence = sharedStart ? `${matchId ?? ''}:${chainId ?? ''}:${sharedStart}:${sharedEnd ?? ''}` : null
  const parsedEnd = Date.parse(sharedEnd ?? '')
  const playbackEnd = Number.isFinite(parsedEnd) ? parsedEnd : Date.parse(sharedStart ?? '') + 45_000
  const playbackKey = occurrence ?? `${matchId ?? ''}:${chainId ?? ''}:${signature}`
  const loading = loadingFor === playbackKey
  const roomCode = session?.session_code, playerId = session?.player_id, playerToken = session?.player_token
  const readRecording = useCallback((id: string, signal: AbortSignal) => {
    if (!roomCode || !playerId || !playerToken || !chainId) return Promise.reject(new Error('Recording context unavailable.'))
    return new GameApi({ session_code: roomCode, player_id: playerId, player_token: playerToken },apiBaseUrl).getRecording(chainId,id,signal)
  },[roomCode,playerId,playerToken,chainId,apiBaseUrl])

  useEffect(() => {
    const audio = new SequencerPlayer(setStep, () => setPlaying(false))
    player.current = audio
    resumeStep.current = 0
    seenStart.current = null
    return () => { invalidate(); player.current = null; audio.dispose() }
  }, [signature, chainId, matchId, invalidate])

  useEffect(() => { player.current?.setVolume(preferences.muted ? 0 : preferences.volume) },
    [preferences.muted, preferences.volume, signature, chainId, matchId])

  useEffect(() => {
    if (!preferences.enabled || !sharedStart || !occurrence || seenStart.current === occurrence) return
    seenStart.current = occurrence
    const saved = parsePattern(signature)
    const audio = player.current
    if (!audio) return
    const current = ++operation.current
    let active = true
    starting.current = true
    const timeline = { startAtMs: Date.parse(sharedStart), endAtMs: playbackEnd, now: serverNow }
    void audio?.start(saved, 0, saved.recordings?.length ? readRecording : undefined, timeline)
      .then(started => { if (active && operation.current === current) setPlaying(started) })
      .catch(() => { if (active && operation.current === current) setError('Tap Play to enable browser audio.') })
      .finally(() => { if (active && operation.current === current) starting.current = false })
    return () => { active = false; invalidate(); audio?.stop() }
  }, [preferences.enabled, sharedStart, sharedEnd, playbackEnd, occurrence, signature, readRecording, serverNow, invalidate])

  // Also cancel a user-started shared occurrence when the stage ends; the auto
  // effect may never have owned it (first unlock was a click).
  useEffect(() => {
    const audio = player.current
    return () => { invalidate(); audio?.stop() }
  }, [occurrence, invalidate])

  function updatePreferences(update: Partial<AudioPreferences>) {
    const next = { ...preferences, ...update }
    if (onAudioPreferences) onAudioPreferences(next)
    else setLocalPreferences(next)
  }

  async function play() {
    if (starting.current) return
    if (sharedStart && serverNow() >= playbackEnd) { setError('Shared listening has ended.'); return }
    starting.current = true
    setLoadingFor(playbackKey)
    const current = ++operation.current
    setError('')
    try {
      // This user gesture unlocks Web Audio; future shared starts can then play.
      if (occurrence) seenStart.current = occurrence
      // Keep this choice even if the stage ends while the sounds are still loading.
      updatePreferences({ enabled: true })
      const offset = resumeStep.current
      const timeline = sharedStart ? {
        startAtMs: Date.parse(sharedStart), endAtMs: playbackEnd, now: serverNow,
      } : undefined
      const started = timeline ? await player.current?.start(pattern, offset, pattern.recordings?.length ? readRecording : undefined, timeline)
        : pattern.recordings?.length ? await player.current?.start(pattern, offset, readRecording) : await player.current?.start(pattern, offset)
      if (operation.current !== current) return
      if (started) setPlaying(true)
    } catch (cause) {
      if (operation.current === current) {
        updatePreferences({ enabled: false })
        setError(cause instanceof Error ? cause.message : 'Audio could not start. Try Play again.')
      }
    }
    finally { if (operation.current === current) { starting.current = false; setLoadingFor(null) } }
  }

  function pause() {
    resumeStep.current = step === null ? 0 : (step + 1) % pattern.step_count
    player.current?.stop()
  }

  const bars = barCount(pattern)
  // Several bars need the scrolling score to stay readable, above all on a phone.
  const rows = useMemo(() => bars > 1 ? scoreRows({ pattern }) : [], [bars, pattern])

  return <section className="ending-player" aria-label={label}>
    <div className="ending-player-top"><span className="ending-disc" aria-hidden="true">♫</span>
      <div><h2>{label}</h2><span>{pattern.tempo} BPM · {barsText(bars)} · {pattern.tracks.length} instruments</span></div>
    </div>
    {renderScore ? renderScore(step) : bars > 1 ? <ScoreView rows={rows} tempo={pattern.tempo} bars={bars} step={step} /> : <div className="ending-pattern" role="img" aria-label={`Musical pattern with ${pattern.tracks.length} instrument rows`}>
      {pattern.tracks.map(track => <div className="ending-pattern-row" key={track.instrument}>
        <span>{INSTRUMENTS[track.instrument]}</span>
        <div>{track.steps.map((active, index) => <i key={index}
          className={`${active ? 'is-note' : ''} ${index === step ? 'is-playing' : ''}`} />)}</div>
      </div>)}
    </div>}
    <progress max={pattern.step_count} value={step === null ? 0 : step + 1} aria-label="Audio progress" />
    <div className="ending-player-controls">
      <button className="arcade-primary" disabled={loading} onClick={() => playing ? pause() : void play()}>
        {loading ? 'Loading audio…' : playing ? 'Ⅱ Pause' : preferences.enabled ? '▶ Play' : '▶ Enable audio & play'}
      </button>
      <span className="ending-announcement" role="status">{playing ? 'Playing loop' : 'Ready to listen'}</span>
      <label>Volume <input type="range" aria-label="Playback volume" min={0} max={1} step={0.05} value={preferences.volume}
        onChange={event => updatePreferences({ volume: Number(event.target.value) })} /></label>
      <button className="arcade-secondary" aria-pressed={preferences.muted} onClick={() => updatePreferences({ muted: !preferences.muted })}>
        {preferences.muted ? 'Unmute' : 'Mute'}</button>
    </div>
    {error && <p role="alert">{error}</p>}
  </section>
}
