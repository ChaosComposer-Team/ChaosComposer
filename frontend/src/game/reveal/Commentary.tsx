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
    {evolution.source === 'ai' && <p>{evolution.musical_change}</p>}
    <Source source={evolution.source} />
  </article>
}

export function Story({ story, versions, open = false }: { story: ChainStory; versions: MusicVersion[]; open?: boolean }) {
  const turning = story.turning_point_version ? versions[story.turning_point_version - 1] : undefined
  const details = [
    [turning ? `The turning point · Round ${turning.round}` : 'The turning point', story.turning_point],
    ['What survived', story.survivor], ['How the feel changed', story.feel],
  ].filter(([, text]) => text)
  return <article className="reveal-story">
    <h3>{story.tagline}</h3>
    <p>{story.journey}</p>
    {story.prompt_reflection && <p className="reveal-reflection">{story.prompt_reflection}</p>}
    {details.length > 0 && <details open={open}><summary>More of the story</summary>
      <dl>{details.map(([title, text]) => <div key={title}><dt>{title}</dt><dd>{text}</dd></div>)}</dl></details>}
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
