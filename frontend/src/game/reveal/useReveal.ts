import { useCallback, useEffect, useRef, useState } from 'react'
import { GameApi } from '../api'
import type { PlayerSession } from '../api'
import type { MusicVersion, RevealStage } from '../endgameTypes'
import type { AudioPreferences } from '../CompositionPlayer'
import { SequencerPlayer } from '../../sequencer/audio'
import { parsePattern } from '../../sequencer/pattern'
import type { MusicalPattern } from '../../sequencer/pattern'
import { loopPosition, stepOf } from './timeline'

const reducedMotion = () => typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** Current step from the shared clock. It also runs while the sound is muted or blocked. */
export function useSharedPlayhead(stage: RevealStage, pattern: Pick<MusicalPattern, 'tempo' | 'step_count'> | undefined, serverNow: () => number) {
  const playhead = useRef<HTMLSpanElement>(null)
  const [step, setStep] = useState<number | null>(null)
  const { play_at, end_at } = stage
  const tempo = pattern?.tempo, stepCount = pattern?.step_count
  useEffect(() => {
    if (!tempo || !stepCount) return
    let frame = 0
    const smooth = !reducedMotion()
    const draw = () => {
      const position = loopPosition({ play_at, end_at }, tempo, serverNow(), stepCount)
      const current = stepOf(position, stepCount)
      setStep(current)
      const line = playhead.current
      if (line) {
        line.hidden = position === null
        if (position !== null) line.style.left = `${(smooth ? position : current! / stepCount) * 100}%`
      }
      frame = requestAnimationFrame(draw)
    }
    frame = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(frame)
  }, [play_at, end_at, tempo, stepCount, serverNow])
  return { playhead, step: tempo ? step : null }
}

/** One audio player for the whole reveal. It never plays two stages at once. */
export function useRevealAudio({ stage, version, session, chainId, apiBaseUrl, serverNow, preferences }: {
  stage: RevealStage; version: MusicVersion | undefined; session: PlayerSession; chainId: string; apiBaseUrl?: string
  serverNow: () => number; preferences: AudioPreferences
}) {
  const player = useRef<SequencerPlayer | null>(null)
  const [failedStage, setFailedStage] = useState<string | null>(null)
  const { enabled, muted, volume } = preferences
  const { play_at, end_at } = stage
  const stageKey = `${play_at}:${end_at}`
  // Polling creates new objects, so compare the saved music itself.
  const signature = version ? JSON.stringify(version.pattern) : null

  useEffect(() => {
    const audio = new SequencerPlayer(() => {}, () => {})
    player.current = audio
    return () => { player.current = null; audio.dispose() }
  }, [])
  useEffect(() => { player.current?.setVolume(muted ? 0 : volume) }, [muted, volume])
  useEffect(() => { if (enabled) void player.current?.prepare().catch(() => {}) }, [enabled])

  const readRecording = useCallback((id: string, signal: AbortSignal) =>
    new GameApi(session, apiBaseUrl).getRecording(chainId, id, signal), [session, apiBaseUrl, chainId])

  useEffect(() => {
    const audio = player.current
    if (!enabled || !signature || !play_at || !audio) return
    let active = true
    const pattern = parsePattern(signature)
    void audio.start(pattern, 0, pattern.recordings?.length ? readRecording : undefined,
      { startAtMs: Date.parse(play_at), endAtMs: Date.parse(end_at), now: serverNow })
      .catch(() => { if (active) setFailedStage(`${play_at}:${end_at}`) })
    return () => { active = false; audio.stop() }
  }, [enabled, signature, play_at, end_at, readRecording, serverNow])

  return { failed: enabled && failedStage === stageKey }
}
