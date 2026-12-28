import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { GameApi, GameApiError, PROMPT_CATEGORIES } from './api'
import type { PlayerSession, PromptCategory, PromptSuggestions } from './api'

const MAX_GUIDANCE = 200
// Long enough for the backend to retry a slow AI request and return its fallback.
const TIMEOUT_MS = 40_000
const CATEGORY_LABELS: Record<PromptCategory, string> = {
  song: 'Song', creative: 'Creative theme', genre: 'Genre', emotion: 'Emotion', scenario: 'Scenario',
}

type Props = {
  session: PlayerSession
  draft: string
  disabled: boolean
  /** Put this text in the prompt field and focus it. Never submits. */
  onUse: (text: string) => void
  onInvalidSession: () => void
}

/** Optional ideas for the prompt form. The draft only changes when the player picks an idea. */
export default function PromptIdeas({ session, draft, disabled, onUse, onInvalidSession }: Props) {
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<'random' | 'guided'>('random')
  const [category, setCategory] = useState<PromptCategory | 'any'>('any')
  const [guidance, setGuidance] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<PromptSuggestions | null>(null)
  const [guided, setGuided] = useState(false) // Whether the ideas on screen were guided.
  const [replacement, setReplacement] = useState('') // An idea waiting to replace the player's own text.
  const [used, setUsed] = useState('')
  const request = useRef<AbortController | null>(null)
  const replaceButton = useRef<HTMLButtonElement>(null)

  useEffect(() => () => request.current?.abort(), [])
  useEffect(() => { if (replacement) replaceButton.current?.focus() }, [replacement])

  async function generate(event: FormEvent) {
    event.preventDefault()
    if (request.current || disabled) return
    if (mode === 'guided' && !guidance.trim()) {
      setError('Describe the kind of prompt you want, or choose Surprise me.')
      return
    }
    const controller = new AbortController()
    request.current = controller
    setLoading(true)
    setError('')
    setReplacement('')
    try {
      const latest = await new GameApi(session).suggestPrompts({
        mode, category, exclude: result?.suggestions.map(idea => idea.text) ?? [],
        ...(mode === 'guided' ? { guidance: guidance.trim() } : {}),
      }, AbortSignal.any([controller.signal, AbortSignal.timeout(TIMEOUT_MS)]))
      if (controller.signal.aborted) return
      setResult(latest)
      setGuided(mode === 'guided')
    } catch (cause) {
      if (controller.signal.aborted) return
      const status = cause instanceof GameApiError ? cause.status : 0
      if (status === 401 || status === 404) { onInvalidSession(); return }
      const retryAfter = cause instanceof GameApiError ? cause.retryAfter : undefined
      setError(status === 429
        ? `You're clicking too rapidly — please wait ${retryAfter ? `${retryAfter}s` : 'a moment'} before asking for more ideas.`
        : status === 422 ? 'That guidance cannot be used. Change it and try again.'
        : status === 409 ? 'Prompt ideas are no longer available for this round.'
        : 'Could not get ideas. Try again, or write your own prompt.')
    } finally {
      request.current = null
      if (!controller.signal.aborted) setLoading(false)
    }
  }

  function choose(text: string) {
    // Text the player wrote or edited is only replaced after they confirm.
    if (draft.trim() && draft !== used && draft !== text) setReplacement(text)
    else apply(text)
  }

  function apply(text: string) {
    setReplacement('')
    setUsed(text)
    onUse(text)
  }

  return (
    <div className="arcade-ideas">
      <button type="button" className="arcade-secondary" aria-expanded={open} aria-controls="prompt-ideas"
        onClick={() => setOpen(value => !value)}>
        {open ? 'Hide AI prompt ideas' : 'Generate prompt with AI'}
      </button>
      <div id="prompt-ideas" className="arcade-ideas-panel" hidden={!open}>
        <form onSubmit={event => void generate(event)} noValidate>
          <fieldset disabled={loading || disabled}>
            <legend>How should we help?</legend>
            <label><input type="radio" name="idea-mode" checked={mode === 'random'}
              onChange={() => { setMode('random'); setError('') }} /> Surprise me</label>
            <label><input type="radio" name="idea-mode" checked={mode === 'guided'}
              onChange={() => { setMode('guided'); setError('') }} /> Give me inspiration</label>
          </fieldset>
          {mode === 'guided' && <div className="arcade-lobby-field">
            <label htmlFor="idea-guidance">What are you in the mood for?</label>
            <input id="idea-guidance" type="text" value={guidance} maxLength={MAX_GUIDANCE}
              placeholder="e.g. a funny horror theme" disabled={loading || disabled}
              onChange={event => { setGuidance(event.target.value); setError('') }} />
          </div>}
          <div className="arcade-lobby-field">
            <label htmlFor="idea-category">Prompt type</label>
            <select id="idea-category" value={category} disabled={loading || disabled}
              onChange={event => setCategory(event.target.value as PromptCategory | 'any')}>
              <option value="any">Any / mixed</option>
              {PROMPT_CATEGORIES.map(name => <option key={name} value={name}>{CATEGORY_LABELS[name]}</option>)}
            </select>
          </div>
          <button type="submit" className="arcade-secondary" disabled={loading || disabled}>
            {loading ? 'Finding ideas…' : result ? 'Get different ideas' : 'Get three ideas'}
          </button>
        </form>
        {loading && <p role="status">Finding ideas. You can keep writing your own prompt.</p>}
        {error && <p className="arcade-error" role="alert">{error}</p>}
        {result && !loading && <>
          <p role="status">{result.source === 'ai' ? 'AI ideas. Pick one to edit it before you submit.'
            : `AI could not help this time, so these are ready-made ideas.${guided ? ' They may not match your request.' : ''}`}</p>
          <ul aria-label="Prompt ideas">
            {result.suggestions.map(idea => <li key={idea.text}>
              <button type="button" className="arcade-idea" disabled={disabled} aria-pressed={draft === idea.text}
                onClick={() => choose(idea.text)}>
                <span>{idea.text}</span><small>{CATEGORY_LABELS[idea.category]}</small>
              </button>
            </li>)}
          </ul>
        </>}
        {replacement && !loading && <div className="arcade-ideas-replace" role="group" aria-label="Replace your prompt">
          <p>Replace what you wrote with “{replacement}”?</p>
          <button type="button" ref={replaceButton} className="arcade-secondary" disabled={disabled}
            onClick={() => apply(replacement)}>Replace my text</button>
          <button type="button" className="arcade-secondary"
            onClick={() => { setReplacement(''); onUse(draft) }}>Keep my text</button>
        </div>}
      </div>
    </div>
  )
}
