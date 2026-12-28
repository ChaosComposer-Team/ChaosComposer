import type { ChainStory, EndgameState, MusicVersion } from '../endgameTypes'
import { Avatar } from './Avatar'
import { versionColours } from './players'

function Source({ source }: { source: 'ai' | 'measured' }) {
  return <small className={`reveal-source is-${source}`}>{source === 'ai' ? '✦ AI host, reading the score' : '♪ Straight from the score'}</small>
}

export function Commentary({ version, state }: { version: MusicVersion; state: EndgameState }) {
  const evolution = version.evolution
  if (!evolution) return null
  return <article className="reveal-comment">
    <div className="ending-identity"><Avatar state={state} playerId={version.player_id} name={version.player_name} />
      <div><strong>{version.player_name}</strong><small>Round {version.round}{version.automatically_generated && ' · Saved when time ran out'}</small></div></div>
    <blockquote>{evolution.commentary}</blockquote>
    <ul className="reveal-chips" aria-label="Measured changes">{evolution.chips.map(chip => <li key={chip.text} className={`is-${chip.kind}`}>{chip.text}</li>)}</ul>
    <Source source={evolution.source} />
  </article>
}

/** Who did what, in order. With `onSelect`, each line also plays its version. */
export function Journey({ versions, state, selectedId, onSelect }: {
  versions: MusicVersion[]; state: EndgameState; selectedId?: string | null; onSelect?: (id: string) => void
}) {
  return <ol className="reveal-journey" aria-label="Who did what">{versions.map((version, index) => {
    const content = <><b aria-hidden="true">{index + 1}</b>
      <Avatar state={state} playerId={version.player_id} name={version.player_name} />
      <span><strong>{version.player_name}</strong> {version.evolution?.summary ?? (version.automatically_generated ? 'Passed it on when time ran out' : `Round ${version.round}`)}</span></>
    return <li key={version.version_id}>{onSelect ? <button type="button" aria-label={`Version ${index + 1}, ${version.player_name}: ${version.evolution?.summary ?? `round ${version.round}`}`}
      aria-pressed={selectedId === version.version_id} onClick={() => onSelect(version.version_id)}>{content}<i aria-hidden="true">▶</i></button> : <div>{content}</div>}</li>
  })}</ol>
}

/** The chain in a headline and a few one-line points. */
export function Story({ story, versions }: { story: ChainStory; versions: MusicVersion[] }) {
  const turning = story.turning_point_version ? versions[story.turning_point_version - 1] : undefined
  const points = [
    [turning ? `Turning point, version ${story.turning_point_version}` : 'Turning point', story.turning_point],
    ['What survived', story.survivor], ['The feel', story.feel], ['Back to the prompt', story.prompt_reflection],
  ].filter(([, text]) => text)
  return <article className="reveal-story">
    <h3>{story.tagline}</h3>
    {points.length > 0 && <ul>{points.map(([title, text]) => <li key={title}><strong>{title}</strong> {text}</li>)}</ul>}
    <Source source={story.source} />
  </article>
}

/** Who made what is left. The colours match the notes in the score. */
export function OriginLegend({ story, versions, state }: { story: ChainStory; versions: MusicVersion[]; state: EndgameState }) {
  const total = story.origins.length
  if (!total) return null
  const colours = versionColours(state, versions)
  // One entry for each player, even if they had several rounds.
  const parts = [...new Map(versions.map((version, index) => [version.player_id, { version, colour: colours[index] }])).values()]
    .map(part => ({ ...part, count: story.origins.filter(item => versions[item.version - 1]?.player_id === part.version.player_id).length }))
    .filter(part => part.count)
  return <div className="reveal-origins">
    <div className="reveal-origin-bar" aria-hidden="true">{parts.map(part =>
      <i key={part.version.player_id} style={{ flexGrow: part.count, background: part.colour }} />)}</div>
    <ul aria-label="Whose notes are in the final version">{parts.map(part => <li key={part.version.player_id}>
      <Avatar state={state} playerId={part.version.player_id} name={part.version.player_name} />
      <span>{part.version.player_name} <small>{part.count} of {total}</small></span></li>)}</ul>
  </div>
}
