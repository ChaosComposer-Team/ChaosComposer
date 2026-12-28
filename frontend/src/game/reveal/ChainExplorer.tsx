import { useMemo, useState } from 'react'
import type { PlayerSession } from '../api'
import CompositionPlayer from '../CompositionPlayer'
import type { AudioPreferences } from '../CompositionPlayer'
import type { EndgameState, RevealedChain } from '../endgameTypes'
import { Avatar } from './Avatar'
import { Commentary, OriginLegend, Story } from './Commentary'
import { versionColours } from './players'
import { ScoreView } from './ScoreView'
import { scoreRows } from './score'
import './reveal.css'

/** Browse and replay every saved version locally. It never sends anything to the room. */
export function ChainExplorer({ state, chain, session, apiBaseUrl, finalLabel = 'Final composition', serverNow, audioPreferences, onAudioPreferences }: {
  state: EndgameState; chain: RevealedChain; session: PlayerSession; apiBaseUrl?: string; finalLabel?: string
  serverNow?: () => number; audioPreferences?: AudioPreferences; onAudioPreferences?: (preferences: AudioPreferences) => void
}) {
  const [versionId, setVersionId] = useState<string | null>(null)
  const versions = useMemo(() => chain.versions ?? [], [chain.versions])
  const selected = versions.find(version => version.version_id === versionId)
  const story = chain.evolution?.story
  const shown = selected ?? versions.at(-1)
  const rows = useMemo(() => shown ? scoreRows(shown, { changes: Boolean(selected), story: selected ? null : story }) : null, [shown, selected, story])
  const colours = useMemo(() => !selected && story ? versionColours(state, versions) : undefined, [selected, story, state, versions])

  return <div className="explorer">
    <section className="ending-history" aria-label="Musical transformation history">
      <h2>The musical journey</h2>
      <div>{versions.map((version, index) => <button key={version.version_id} type="button"
        className={`ending-version ${index === versions.length - 1 ? 'is-final' : ''}`}
        aria-pressed={versionId === version.version_id}
        onClick={() => setVersionId(value => value === version.version_id ? null : version.version_id)}>
        <span>ROUND {version.round}{index === versions.length - 1 ? ' · FINAL' : ''}</span>
        <strong><Avatar state={state} playerId={version.player_id} name={version.player_name} />▶ {version.player_name}</strong>
        {version.automatically_generated && <small>Automatic carry-forward</small>}
        {version.evolution && <small>{version.evolution.chips.slice(0, 2).map(chip => chip.text).join(' · ')}</small>}
      </button>)}</div>
    </section>
    <CompositionPlayer pattern={selected?.pattern ?? chain.pattern} session={session} chainId={chain.chain_id} apiBaseUrl={apiBaseUrl}
      label={selected ? `Round ${selected.round} · ${selected.player_name}` : finalLabel}
      matchId={state.match_id} serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences}
      renderScore={rows && shown ? step => <ScoreView rows={rows} tempo={shown.pattern.tempo} step={step}
        legend={Boolean(selected?.evolution?.changes)} origins={colours} /> : undefined} />
    {!selected && story && <OriginLegend story={story} versions={versions} state={state} />}
    {selected ? <Commentary key={selected.version_id} version={selected} state={state} />
      : story && <Story story={story} versions={versions} />}
  </div>
}
