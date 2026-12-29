import { useEffect, useMemo, useRef, useState } from 'react'
import type { PlayerSession } from '../api'
import type { AudioPreferences } from '../CompositionPlayer'
import type { EndgameCommand, EndgameState, MusicVersion, RevealStage } from '../endgameTypes'
import { barCount, barsText } from '../../sequencer/pattern'
import { Avatar } from './Avatar'
import { ScoreView } from './ScoreView'
import { scoreRows } from './score'
import { Commentary, Journey, OriginLegend } from './Commentary'
import { versionColours } from './players'
import { stageAt } from './timeline'
import { useRevealAudio, useSharedPlayhead } from './useReveal'
import './reveal.css'

const FETCH_DELAY_MS = 120
const FETCH_RETRY_MS = 450

function useStageIndex(state: EndgameState, serverNow: () => number) {
  const reveal = state.reveal!
  const [index, setIndex] = useState(() => stageAt(reveal, serverNow()))
  useEffect(() => {
    const update = () => setIndex(stageAt(reveal, serverNow()))
    update()
    const timer = window.setInterval(update, 50)
    return () => window.clearInterval(timer)
  }, [reveal, serverNow])
  return Math.min(index, reveal.stages.length - 1)
}

function Rail({ stages, current, state }: { stages: RevealStage[]; current: number; state: EndgameState }) {
  const list = useRef<HTMLOListElement>(null)
  useEffect(() => {
    // Narrow screens scroll the timeline sideways. Never scroll the page.
    const active = list.current?.querySelector<HTMLElement>('.is-active')
    if (list.current && active) list.current.scrollLeft = active.offsetLeft - list.current.offsetLeft - 60
  }, [current])
  return <ol className="reveal-rail" ref={list} aria-label="Contributors in this chain">
    {stages.filter(stage => stage.kind === 'version').map((stage, position) => {
      const status = stage.index < current ? 'is-done' : stage.index === current ? 'is-active' : 'is-next'
      return <li key={stage.index} className={status} aria-current={stage.index === current ? 'step' : undefined}
        style={{ animationDelay: `${position * 140}ms` }}>
        <Avatar state={state} playerId={stage.player_id} name={stage.player_name} />
        <span><strong>{stage.player_name}</strong><small>Round {stage.round}</small></span>
      </li>
    })}
    <li className={`reveal-rail-end ${current === stages.length - 1 ? 'is-active' : 'is-next'}`}
      aria-current={current === stages.length - 1 ? 'step' : undefined}>
      <span className="reveal-rail-star" aria-hidden="true">★</span><span><strong>Finale</strong></span></li>
  </ol>
}

export function RevealTheatre({ state, session, apiBaseUrl, busy, submit, serverNow, paused = false, audioPreferences, onAudioPreferences, refresh, promptCredit }: {
  state: EndgameState; session: PlayerSession; apiBaseUrl?: string; busy: boolean
  submit: (action: string, fields?: Partial<EndgameCommand>) => Promise<boolean>
  /** The game clock. While the host holds the timer, the music stops too. */
  serverNow: () => number; paused?: boolean; audioPreferences: AudioPreferences; onAudioPreferences: (preferences: AudioPreferences) => void
  refresh: () => void; promptCredit: string
}) {
  const reveal = state.reveal!, chain = state.chain!
  const current = useStageIndex(state, serverNow)
  const stage = reveal.stages[current]
  const versions = useMemo(() => chain.versions ?? [], [chain.versions])
  const finale = stage.kind === 'finale'
  const ready = stage.kind === 'intro' || (finale ? Boolean(chain.original_prompt) : versions.length >= stage.version!)
  // Until the new music arrives, keep the previous version on screen instead of an empty space.
  const version: MusicVersion | undefined = ready ? versions[(stage.version ?? 0) - 1] : versions.at(-1)
  const isHost = Boolean(state.room.players.find(player => player.player_id === session.player_id)?.is_host)

  // The server releases each stage when it starts, so every browser asks right after that.
  useEffect(() => {
    if (ready) return
    const wait = Math.max(0, Date.parse(stage.start_at) + FETCH_DELAY_MS - serverNow())
    let retry = 0
    const first = window.setTimeout(() => { refresh(); retry = window.setInterval(refresh, FETCH_RETRY_MS) }, wait)
    return () => { window.clearTimeout(first); window.clearInterval(retry) }
  }, [ready, stage.start_at, refresh, serverNow])

  const { playhead, step } = useSharedPlayhead(stage, ready ? version?.pattern : undefined, serverNow)
  const { failed } = useRevealAudio({ stage, version: ready && !paused ? version : undefined, session, chainId: chain.chain_id, apiBaseUrl, serverNow, preferences: audioPreferences })

  const story = chain.evolution?.story
  const rows = useMemo(() => version ? scoreRows(version, { changes: !finale, story: finale ? story : null }) : [], [version, finale, story])
  const colours = useMemo(() => finale && ready ? versionColours(state, versions) : undefined, [finale, ready, state, versions])
  const isLast = stage.kind === 'version' && stage.version === reveal.stages.filter(item => item.kind === 'version').length
  const change = (update: Partial<AudioPreferences>) => onAudioPreferences({ ...audioPreferences, ...update })

  return <section className={`reveal is-${stage.kind} ${isLast ? 'is-last' : ''}`} aria-label="Musical evolution">
    <Rail stages={reveal.stages} current={current} state={state} />
    <div className="reveal-stage">
      <div className={`reveal-stage-backdrop is-${stage.kind}`} key={`backdrop-${stage.index}`} aria-hidden="true" />
      {stage.kind === 'intro' ? <div className="reveal-intro">
        <span className="ending-kicker">Track {state.chain_index + 1} of {state.chain_count}</span>
        <h2>How did we get here?</h2>
        <p>{versions.length || reveal.stages.length - 2} versions. One loop. Let’s watch it change.</p>
        <div className="reveal-cue" aria-hidden="true"><i /><i /><i /></div>
      </div> : <>
        {!finale && <div className="reveal-sweep" key={`sweep-${stage.index}`} aria-hidden="true" />}
        {finale && ready && <div className="reveal-prompt prompt-card" role="region" aria-label="Original prompt">
          <span className="prompt-card-label">It all started with</span>
          <h2 className="prompt-card-quote">“{chain.original_prompt}”</h2>
          <p>{promptCredit}</p>
        </div>}
        <div className="reveal-columns" key={finale ? 'finale' : `stage-${stage.index}`}>
          <div className="reveal-score">
            <header>
              <strong>{finale ? 'The final version' : version ? `Version ${versions.indexOf(version) + 1}` : 'Next version'}</strong>
              {version && <span>{version.pattern.tempo} BPM{barCount(version.pattern) > 1 && ` · ${barsText(barCount(version.pattern))}`}</span>}
              {isLast && ready && <em>Final version</em>}
            </header>
            {version ? <ScoreView rows={rows} tempo={version.pattern.tempo} bars={barCount(version.pattern)} step={step} playheadRef={playhead}
              legend={!finale && stage.version !== 1} origins={colours} />
              : <p className="score-silence">Cueing the music…</p>}
            {finale && ready && story && <OriginLegend story={story} versions={versions} state={state} />}
          </div>
          <div className="reveal-host" aria-live="polite">
            {finale ? ready && <div className="reveal-story">{story?.tagline && <h3>{story.tagline}</h3>}<Journey versions={versions} state={state} /></div>
              : ready && version ? <Commentary key={version.version_id} version={version} state={state} />
                : <div className="reveal-next"><span className="ending-kicker">Up next</span>
                  <Avatar state={state} playerId={stage.player_id} name={stage.player_name} /><strong>{stage.player_name}</strong></div>}
          </div>
        </div>
      </>}
    </div>
    <footer className="reveal-controls">
      <div>
        {!audioPreferences.enabled ? <button type="button" className="arcade-primary" onClick={() => change({ enabled: true, muted: false })}>♪ Turn on sound</button>
          : <button type="button" className="arcade-secondary" aria-pressed={audioPreferences.muted} onClick={() => change({ muted: !audioPreferences.muted })}>
            {audioPreferences.muted ? 'Unmute' : 'Mute'}</button>}
        {audioPreferences.enabled && <label>Volume <input type="range" aria-label="Playback volume" min={0} max={1} step={0.05} value={audioPreferences.volume}
          onChange={event => change({ volume: Number(event.target.value) })} /></label>}
        {!audioPreferences.enabled && <span className="ending-muted">The room keeps going without it.</span>}
        {failed && <span role="status">No sound for this version. The next one will try again.</span>}
      </div>
      {isHost && <div>
        {!finale && <button type="button" className="arcade-secondary" disabled={busy} onClick={() => void submit('reveal_skip')}>Skip to voting</button>}
        <button type="button" className="arcade-primary" disabled={busy} onClick={() => void submit('reveal_next', { reveal_index: current })}>
          {finale ? 'Start voting →' : 'Next →'}</button>
      </div>}
    </footer>
  </section>
}
