import { useEffect, useEffectEvent, useRef, useState } from 'react'
import type { ChangeEvent, CSSProperties } from 'react'
import BarNavigator from './BarNavigator'
import GridCell from './GridCell'
import StepHeader from './StepHeader'
import { insertPercussionPreset, PERCUSSION_PRESETS } from './presets'
import VoiceRecorder from './VoiceRecorder'
import PianoRoll from './PianoRoll'
import { SequencerPlayer } from './audio'
import { useBarView } from './useBarView'
import { eventCell, useGridStroke } from './useGridStroke'
import {
  barCount, barsText, createPattern, fitPattern, INSTRUMENTS, isValidTempo, MAX_TEMPO, MIN_TEMPO,
  parsePattern, serializePattern, toggleStep, upgradePattern,
  MAX_NOTES,
} from './pattern'
import type { MusicalPattern } from './pattern'
import type { Instrument } from './pattern'
import './bars.css'

const SAVE_KEY = 'chaoscomposer.pattern.v1'

interface BeatSequencerProps {
  initialPattern?: MusicalPattern
  /** The length that the host chose. Loaded music must fit it. */
  bars?: number
  focusOnMount?: boolean
  showStarterBeat?: boolean
  onUploadRecording?: (blob: Blob, signal: AbortSignal) => Promise<string>
  onReadRecording?: (id: string, signal: AbortSignal) => Promise<Blob>
  onGenerateStarter?: (signal: AbortSignal) => Promise<MusicalPattern>
  locked?: boolean
  onPatternChange?: (pattern: MusicalPattern) => void
  onSubmit?: () => void
  submitDisabled?: boolean
  submitLabel?: string
}

export default function BeatSequencer({
  initialPattern, bars, onGenerateStarter, onUploadRecording, onReadRecording, locked = false, onPatternChange, onSubmit,
  focusOnMount = false, showStarterBeat = false, submitDisabled = false, submitLabel = 'Submit pattern',
}: BeatSequencerProps) {
  const [pattern, setPattern] = useState(() => initialPattern ?? createPattern(bars))
  const patternRef = useRef(pattern)
  const [tempoDraft, setTempoDraft] = useState(String(initialPattern?.tempo ?? 120))
  const [playback, setPlayback] = useState<'stopped' | 'starting' | 'playing'>('stopped')
  const [activeStep, setActiveStep] = useState<number | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [starter, setStarter] = useState<MusicalPattern | null>(null)
  const [starterError, setStarterError] = useState('')
  const [generating, setGenerating] = useState(false)
  const generator = useRef<AbortController | null>(null)
  const [importing, setImporting] = useState(false)
  const playerRef = useRef<SequencerPlayer | null>(null)
  const fileRef = useRef<HTMLInputElement | null>(null)
  const sequencerRef = useRef<HTMLElement | null>(null)
  const beatGrid = useRef<HTMLDivElement | null>(null)
  const pitchGrid = useRef<HTMLDivElement | null>(null)
  const patternBars = barCount(pattern)
  const view = useBarView([beatGrid, pitchGrid], patternBars)
  const [following, setFollowing] = useState(true)
  const tempoInvalid = tempoDraft.trim() === '' || !isValidTempo(Number(tempoDraft))

  const gridStroke = useGridStroke((cells, active) => {
    if (locked || importing) return
    let next = patternRef.current
    const previews = new Set<Instrument>()
    for (const { row, step } of cells) {
      const track = next.tracks.find(candidate => candidate.instrument === row)
      if (track && track.steps[step] !== active && (!active || (track.notes?.length ?? 0) < MAX_NOTES)) {
        next = toggleStep(next, track.instrument, step)
        if (active) previews.add(track.instrument)
      }
    }
    if (next !== patternRef.current) updatePattern(next)
    for (const instrument of previews) void previewStep(instrument)
  })

  const canPlay = playback === 'stopped' && !importing && !tempoInvalid

  useEffect(() => {
    if (focusOnMount) sequencerRef.current?.focus({ preventScroll: true })
  }, [focusOnMount])

  const handlePlaybackShortcut = useEffectEvent((event: KeyboardEvent) => {
    if (event.key !== ' ' || event.defaultPrevented || event.isComposing ||
        event.altKey || event.ctrlKey || event.metaKey) return

    const target = event.target
    if (!(target instanceof Element) ||
        (target !== document.body && !sequencerRef.current?.contains(target))) return

    const gridButton = target.closest('.grid-scroll button.step')
    const control = target.closest('button, input, select, textarea, a, summary, audio, video, [contenteditable]')
    if (event.shiftKey ? !gridButton : control) return
    if (playback === 'stopped' && !canPlay) return

    event.preventDefault()
    if (event.repeat) return
    if (playback === 'stopped') void play()
    else playerRef.current?.stop()
  })

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      handlePlaybackShortcut(event)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  useEffect(() => {
    const player = new SequencerPlayer(setActiveStep, () => setPlayback('stopped'))
    playerRef.current = player
    const stopWhenHidden = () => {
      if (document.hidden) player.stop()
    }
    document.addEventListener('visibilitychange', stopWhenHidden)
    return () => {
      document.removeEventListener('visibilitychange', stopWhenHidden)
      const pending = generator.current
      generator.current = null
      pending?.abort()
      player.dispose()
      playerRef.current = null
    }
  }, [])

  const followPlayback = useEffectEvent((step: number) => { if (following && patternBars > 1) view.follow(step) })
  useEffect(() => { if (activeStep !== null) followPlayback(activeStep) }, [activeStep])

  useEffect(() => {
    if (locked) generator.current?.abort()
  }, [locked])

  function updatePattern(next: MusicalPattern) {
    if (locked) return
    if (JSON.stringify(next.recordings ?? []) !== JSON.stringify(patternRef.current.recordings ?? [])) playerRef.current?.stop()
    patternRef.current = next
    setPattern(next)
    onPatternChange?.(next)
    playerRef.current?.updatePattern(next)
    setMessage('')
    setError('')
  }

  function changeStep(instrument: Instrument, step: number, active: boolean) {
    if (locked || importing) return
    updatePattern(toggleStep(pattern, instrument, step))
    if (!active) void previewStep(instrument)
  }

  async function previewStep(instrument: Instrument) {
    const player = playerRef.current
    if (!player) return
    try {
      await player.preview(instrument)
    } catch {
      if (playerRef.current === player) setError('The step was added, but its sound could not play. Check your browser audio permissions.')
    }
  }

  async function generate() {
    if (!onGenerateStarter || locked || importing || generator.current) return
    const controller = new AbortController()
    const original = patternRef.current
    generator.current = controller
    setGenerating(true)
    setStarter(null)
    setStarterError('')
    setError('')
    try {
      const next = await onGenerateStarter(AbortSignal.any([controller.signal, AbortSignal.timeout(60000)]))
      if (controller.signal.aborted) return
      if (patternRef.current === original) applyStarter(next)
      else setStarter(next)
    } catch (cause) {
      if (!controller.signal.aborted) {
        const isRateLimit = typeof cause === 'object' && cause !== null && 'status' in cause && cause.status === 429
        const retryAfter = isRateLimit && 'retryAfter' in cause && typeof cause.retryAfter === 'number'
          ? cause.retryAfter : undefined
        const text = isRateLimit
          ? `You're clicking too rapidly — please wait ${retryAfter ? `${retryAfter}s` : 'a moment'} before generating another starter.`
          : cause instanceof Error ? cause.message : 'Generation failed.'
        setStarterError(text)
      }
    } finally {
      if (generator.current === controller) {
        generator.current = null
        setGenerating(false)
      }
    }
  }

  function loadPattern(json: string, success: string) {
    const saved = parsePattern(json)
    const next = bars === undefined ? saved : fitPattern(saved, bars)
    replacePattern(next, success)
  }

  function replacePattern(next: MusicalPattern, success: string) {
    playerRef.current?.stop()
    updatePattern(next)
    setTempoDraft(String(next.tempo))
    setMessage(success)
  }

  /** Editing one bar while another one plays must not pull the view away. */
  function holdView() {
    if (playback !== 'stopped') setFollowing(false)
  }

  function applyStarter(next: MusicalPattern) {
    replacePattern(next, 'Starter loaded. You can now edit every note.')
    setStarter(null)
  }

  async function play(next = pattern) {
    const player = playerRef.current
    if (!player) return
    setError('')
    const startup = next.recordings?.length ? player.start(next, 0, onReadRecording) : player.start(next)
    setPlayback('starting')
    try {
      if (await startup && playerRef.current === player) setPlayback('playing')
    } catch {
      setError('Audio could not start. Check your browser audio permissions, then try Play again.')
      setPlayback('stopped')
    }
  }

  function playStarterBeat() {
    const next = insertPercussionPreset(patternRef.current, 'Four on the floor')
    updatePattern(next)
    void play(next)
  }

  function changeTempo(value: string) {
    setTempoDraft(value)
    if (value.trim() !== '' && isValidTempo(Number(value))) {
      updatePattern({ ...pattern, tempo: Number(value) })
    }
  }

  function save() {
    try {
      localStorage.setItem(SAVE_KEY, serializePattern(pattern))
      setError('')
      setMessage('Pattern saved in this browser.')
    } catch {
      setError('Browser storage is unavailable. Use Export JSON to save a file.')
    }
  }

  function reloadSaved() {
    try {
      const saved = localStorage.getItem(SAVE_KEY)
      if (saved === null) throw new Error('Save a pattern in this browser first.')
      loadPattern(saved, 'Saved pattern loaded.')
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The saved pattern could not be loaded.')
    }
  }

  function exportFile() {
    const blob = new Blob([serializePattern(pattern)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'chaoscomposer-pattern.json'
    link.click()
    // Give the browser time to start consuming the download.
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    setError('')
    setMessage('Pattern exported as chaoscomposer-pattern.json.')
  }

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setImporting(true)
    setMessage('')
    try {
      if (file.size > 512 * 1024) throw new Error('Choose a pattern JSON file smaller than 512 KB.')
      loadPattern(await file.text(), `Loaded ${file.name}.`)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The file could not be read.')
    } finally {
      setImporting(false)
    }
  }

  return (
    <section ref={sequencerRef} className="sequencer" tabIndex={-1} aria-labelledby="sequencer-title">
      <div className="sequencer-heading">
        <h1 id="sequencer-title">Beat sequencer</h1>
        <span className="loop-length">{barsText(patternBars)} · {pattern.step_count} steps</span>
        {onSubmit && <div className="submit-pattern">
          <button className="primary" onClick={onSubmit} disabled={submitDisabled || importing || tempoInvalid}>{submitLabel}</button>
        </div>}
      </div>

      {showStarterBeat && <button type="button" disabled={locked || !canPlay} onClick={playStarterBeat}>
        Add and play starter beat
      </button>}
      {onGenerateStarter && <section className="starter-controls" aria-label="AI starter composition">
        <button className="starter-generate-btn" disabled={locked || generating || importing} onClick={() => void generate()}>
          <span className="starter-btn-label">
            <span aria-hidden="true" className="starter-btn-sizer">Generate AI starter</span>
            <span aria-hidden="true" className="starter-btn-sizer">Regenerate starter</span>
            <span aria-hidden="true" className="starter-btn-sizer">Generating…</span>
            <span className="starter-btn-text">{generating ? 'Generating…' : starter ? 'Regenerate starter' : 'Generate AI starter'}</span>
          </span>
        </button>
        {!starter && !starterError && <span className="starter-hint">The generated starter replaces the current pattern.</span>}
        {starterError && <p className="error starter-error" role="alert">{starterError}</p>}
        {starter && <div className="transport">
          <span>Starter ready. Your pattern changed while it was generating.</span>
          <button disabled={locked || generating || importing} onClick={() => applyStarter(starter)}>Replace with starter</button>
          <button onClick={() => setStarter(null)}>Discard starter</button>
        </div>}
      </section>}
      <div className="transport studio-transport">
        <div className="playback-controls">
          <button className="primary" onClick={() => void play()}
            disabled={!canPlay} aria-keyshortcuts="Space Shift+Space">
            {playback === 'starting' ? 'Starting…' : 'Play'}
          </button>
          <button onClick={() => playerRef.current?.stop()} disabled={playback === 'stopped'}
            aria-keyshortcuts="Space Shift+Space">Stop</button>
        </div>
        <div className="tempo-control">
          <label htmlFor="tempo">Tempo <span>BPM</span></label>
          <input id="tempo" type="number" min={MIN_TEMPO} max={MAX_TEMPO} step="any"
            value={tempoDraft} disabled={importing || locked} aria-invalid={tempoInvalid}
            aria-describedby="tempo-hint" onChange={(event) => changeTempo(event.target.value)}
            onBlur={() => setTempoDraft(String(pattern.tempo))} />
          <span id="tempo-hint">{tempoInvalid ? 'Enter 30–300 BPM' : '30–300 BPM'}</span>
        </div>
        <span className={`playback-state ${playback}`} role="status">
          {playback === 'playing' ? 'Playing' : playback === 'starting' ? 'Starting audio' : 'Stopped'}
        </span>
        <p className="shortcut-hint">
          <span><kbd>Space</kbd> Play or stop</span>
          <span><kbd>Shift</kbd> + <kbd>Space</kbd> From a grid cell</span>
          <a href={`${import.meta.env.BASE_URL}samples/ATTRIBUTION.md`}>Sample credits</a>
        </p>
        {patternBars > 1 && <BarNavigator pattern={pattern} bar={view.bar} activeStep={activeStep} following={following}
          onFollow={setFollowing} onSelect={bar => { holdView(); view.goToBar(bar) }} />}
      </div>
      <div ref={beatGrid} className="grid-scroll" tabIndex={0} role="region" aria-label="Beat grid, scroll horizontally on small screens" {...gridStroke}
        onScroll={event => view.onScroll(event.currentTarget)} onWheel={holdView} onPointerDownCapture={holdView}>
        <table className={`beat-grid ${patternBars > 1 ? 'is-long' : ''}`} style={{ '--bars': patternBars } as CSSProperties}>
          <caption>Tap to toggle a step. Drag from an empty step to add, or from an active step to erase.</caption>
          <StepHeader label="Instrument" stepCount={pattern.step_count} activeStep={activeStep} />
          <tbody onClick={event => {
            const cell = eventCell(event.target)
            if (cell) void changeStep(cell.row as Instrument, cell.step, cell.button.getAttribute('aria-pressed') === 'true')
          }}>{pattern.tracks.map((track) => (
            <tr key={track.instrument}>
              <th scope="row">{INSTRUMENTS[track.instrument]}</th>
              {track.steps.map((active, step) => (
                <GridCell key={step} row={track.instrument} name={INSTRUMENTS[track.instrument]} step={step} bars={patternBars}
                  state={active ? 'active' : ''} text={active ? '●' : ''} pressed={active} playing={activeStep === step} disabled={importing || locked} />
              ))}
            </tr>
          ))}</tbody>
        </table>
      </div>

      {pattern.tracks.length < Object.keys(INSTRUMENTS).length && <label className="add-instrument">
        Add instrument
        <select aria-label="Add instrument" value="" disabled={importing || locked} onChange={(event) => {
          const instrument = event.target.value as Instrument
          updatePattern({ ...pattern, tracks: [...pattern.tracks, { instrument, steps: Array<boolean>(pattern.step_count).fill(false), ...(pattern.schema_version === '2.0' ? {notes: []} : {}) }] })
        }}>
          <option value="" disabled>Choose an instrument</option>
          {(Object.keys(INSTRUMENTS) as Instrument[])
            .filter((instrument) => !pattern.tracks.some((track) => track.instrument === instrument))
            .map((instrument) => <option key={instrument} value={instrument}>{INSTRUMENTS[instrument]}</option>)}
        </select>
      </label>}

      <label className="add-instrument">Add percussion preset
        <select aria-label="Add percussion preset" value="" disabled={locked || importing} onChange={event => {
          updatePattern(insertPercussionPreset(pattern,event.target.value as keyof typeof PERCUSSION_PRESETS))
          setMessage('Percussion added without replacing existing notes.')
        }}>
          <option value="" disabled>Choose a rhythm</option>
          {Object.keys(PERCUSSION_PRESETS).map(preset => <option key={preset}>{preset}</option>)}
        </select>
      </label>
      <PianoRoll pattern={pattern} locked={locked || importing} activeStep={activeStep}
        gridRef={pitchGrid} onGridScroll={view.onScroll} onGridTouch={holdView}
        onChange={updatePattern} onPreview={(instrument,pitch) => {
          void playerRef.current?.preview(instrument,pitch).catch(() => setError('The note preview could not play.'))
        }} />
      {onUploadRecording && <VoiceRecorder ids={pattern.recordings ?? []} locked={locked || importing}
        upload={onUploadRecording} onAdd={id => {
          const current = patternRef.current
          if ((current.recordings?.length ?? 0) < 4)
            updatePattern({...upgradePattern(current), recordings:[...(current.recordings ?? []),id]})
        }}
        onRemove={id => updatePattern({...patternRef.current, recordings:patternRef.current.recordings?.filter(value=>value!==id)})} />}
      <div className="pattern-actions">
        <div className="file-controls">
          <button onClick={save} disabled={importing || tempoInvalid}>Save in browser</button>
          <button onClick={reloadSaved} disabled={importing || locked}>Load saved</button>
          <button onClick={exportFile} disabled={importing || tempoInvalid}>Export JSON</button>
          <button onClick={() => fileRef.current?.click()} disabled={importing || locked}>
            {importing ? 'Loading…' : 'Import JSON'}
          </button>
          <input ref={fileRef} type="file" accept=".json,application/json" hidden
            aria-label="Import pattern file" onChange={(event) => void importFile(event)} />
        </div>
        <button className="clear" disabled={importing || locked} onClick={() => {
          playerRef.current?.stop()
          updatePattern({
            ...pattern,
            tracks: pattern.tracks.map((track) => ({
              ...track, steps: Array<boolean>(pattern.step_count).fill(false), ...(track.notes ? {notes: []} : {}),
            })),
          })
          setMessage('All steps cleared.')
        }}>Clear steps</button>
      </div>
      <div className="feedback">
        {error ? <p className="error" role="alert">{error}</p> : <p role="status">{message}</p>}
      </div>
      <p className="storage-hint">Save keeps one pattern on this device. Export a JSON file to keep more patterns or share a beat.</p>
    </section>
  )
}
