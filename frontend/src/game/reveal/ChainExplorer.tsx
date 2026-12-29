import { useMemo, useState } from 'react'
import type { PlayerSession } from '../api'
import CompositionPlayer from '../CompositionPlayer'
import type { AudioPreferences } from '../CompositionPlayer'
import type { EndgameState, RevealedChain } from '../endgameTypes'
import { barCount } from '../../sequencer/pattern'
import { Commentary, Journey, OriginLegend, Story } from './Commentary'
import { versionColours } from './players'
import { ScoreView } from './ScoreView'
import { scoreRows } from './score'
import './reveal.css'

/** Browse and replay every saved version locally. It never sends anything to the room. */
export function ChainExplorer({ state, chain, session, apiBaseUrl, compact = false, finalLabel = 'Final version', serverNow, audioPreferences, onAudioPreferences }: {
  state: EndgameState; chain: RevealedChain; session: PlayerSession; apiBaseUrl?: string; finalLabel?: string
  /** Only the music. The versions are one click away, and the story is left out. */
  compact?: boolean
  serverNow?: () => number; audioPreferences?: AudioPreferences; onAudioPreferences?: (preferences: AudioPreferences) => void
}) {
  const [versionId, setVersionId] = useState<string | null>(null)
  const versions = useMemo(() => chain.versions ?? [], [chain.versions])
  const selected = versions.find(version => version.version_id === versionId)
  const story = chain.evolution?.story
  const shown = selected ?? versions.at(-1)
  const rows = useMemo(() => shown ? scoreRows(shown, { changes: Boolean(selected), story: selected ? null : story }) : null, [shown, selected, story])
  const colours = useMemo(() => !selected && story ? versionColours(state, versions) : undefined, [selected, story, state, versions])
  const journey = <Journey versions={versions} state={state} selectedId={versionId}
    onSelect={id => setVersionId(value => value === id ? null : id)} />

  return <div className={`explorer${compact ? ' is-compact' : ''}`}><div className="explorer-body">
    <div>
      <CompositionPlayer pattern={selected?.pattern ?? chain.pattern} session={session} chainId={chain.chain_id} apiBaseUrl={apiBaseUrl}
        label={selected ? `Version ${versions.indexOf(selected) + 1} · ${selected.player_name}` : finalLabel}
        matchId={state.match_id} serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences}
        renderScore={rows && shown ? step => <ScoreView rows={rows} tempo={shown.pattern.tempo} bars={barCount(shown.pattern)} step={step}
          legend={Boolean(selected?.evolution?.changes)} origins={colours} /> : undefined} />
      {!compact && !selected && story && <OriginLegend story={story} versions={versions} state={state} />}
    </div>
    {versions.length > 0 && (compact ? <details className="explorer-versions"><summary>Hear each version</summary>{journey}</details>
      : <div className="explorer-side">
        <section aria-label="Musical transformation history"><h2>The musical journey</h2>{journey}</section>
        {selected ? <Commentary key={selected.version_id} version={selected} state={state} />
          : story && <Story story={story} versions={versions} />}
      </div>)}
  </div></div>
}
