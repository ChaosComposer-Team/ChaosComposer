// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import CompositionPlayer from './CompositionPlayer'
import { createPattern } from '../sequencer/pattern'

const engine = vi.hoisted(() => ({start:vi.fn(async()=>true),stop:vi.fn(),dispose:vi.fn(),volume:vi.fn()}))
vi.mock('../sequencer/audio',()=>({SequencerPlayer:class {
  private onStop:()=>void
  constructor(_:unknown,onStop:()=>void) {this.onStop=onStop}
  start=engine.start
  stop(){engine.stop();this.onStop()}
  dispose(){engine.dispose()}
  setVolume=engine.volume
}}))
const pattern = createPattern()
const start = new Date(1000).toISOString(), end = new Date(46_000).toISOString()
const now = () => 12_500
beforeEach(()=>{vi.clearAllMocks();engine.start.mockReset().mockResolvedValue(true)})
afterEach(()=>{cleanup();vi.restoreAllMocks()})

it('joins the authoritative position on first unlock and does not restart on duplicate state',async()=>{
  const view=render(<CompositionPlayer pattern={pattern} matchId="g1" chainId="chain1" sharedStart={start} sharedEnd={end} serverNow={now}/>)
  fireEvent.click(screen.getByRole('button',{name:/Enable audio/}));await act(async()=>{})
  expect(engine.start).toHaveBeenCalledOnce()
  expect(engine.start.mock.calls[0]).toEqual([pattern,0,undefined,{startAtMs:1000,endAtMs:46_000,now}])
  view.rerender(<CompositionPlayer pattern={{...pattern}} matchId="g1" chainId="chain1" sharedStart={start} sharedEnd={end} serverNow={now}/>)
  await act(async()=>{})
  expect(engine.start).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('button',{name:'Mute'}))
  expect(engine.volume).toHaveBeenLastCalledWith(0)
  expect(engine.start).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('button',{name:/Pause/}))
  expect(engine.stop).toHaveBeenCalled()
  view.rerender(<CompositionPlayer pattern={pattern} matchId="g1" chainId="chain1" sharedStart={start} sharedEnd={end} serverNow={now}/>)
  expect(engine.start).toHaveBeenCalledOnce()
})

it('stops when listening ends and ignores a stale asynchronous load completion',async()=>{
  let resolve!:(value:boolean)=>void
  engine.start.mockImplementationOnce(()=>new Promise<boolean>(done=>{resolve=done}))
  const view=render(<CompositionPlayer pattern={pattern} sharedStart={start} sharedEnd={end} serverNow={now}/>)
  fireEvent.click(screen.getByRole('button',{name:/Enable audio/}))
  expect((screen.getByRole('button',{name:'Loading audio…'}) as HTMLButtonElement).disabled).toBe(true)
  view.rerender(<CompositionPlayer pattern={pattern} sharedStart={null} serverNow={now}/>)
  expect(engine.stop).toHaveBeenCalled()
  await act(async()=>resolve(true))
  expect(screen.queryByRole('button',{name:/Pause/})).toBeNull()
  // The player asked for sound, so the next stage must not ask again.
  expect((screen.getByRole('button',{name:'▶ Play'}) as HTMLButtonElement).disabled).toBe(false)
})

it('forgets the sound choice when the browser cannot start audio',async()=>{
  engine.start.mockRejectedValueOnce(new Error('Blocked'))
  render(<CompositionPlayer pattern={pattern}/>)
  fireEvent.click(screen.getByRole('button',{name:/Enable audio/}));await act(async()=>{})
  expect(screen.getByText('Blocked')).toBeTruthy()
  expect(screen.getByRole('button',{name:/Enable audio/})).toBeTruthy()
})

it('preserves enabled audio across chains and rejects prior-match occurrences',async()=>{
  const preferences={enabled:true,volume:0.4,muted:false}
  const view=render(<CompositionPlayer pattern={pattern} matchId="g1" chainId="same-chain" sharedStart={start} sharedEnd={end} serverNow={now} audioPreferences={preferences}/>)
  await act(async()=>{})
  expect(engine.start).toHaveBeenCalledOnce()
  view.rerender(<CompositionPlayer pattern={pattern} matchId="g2" chainId="same-chain" sharedStart={start} sharedEnd={end} serverNow={now} audioPreferences={preferences}/>)
  await act(async()=>{})
  expect(engine.dispose).toHaveBeenCalledOnce()
  expect(engine.start).toHaveBeenCalledTimes(2)
  view.unmount()
  expect(engine.dispose).toHaveBeenCalledTimes(2)
})

it('keeps historical replay local and has no shared HTTP side effects',async()=>{
  const network=vi.fn();vi.stubGlobal('fetch',network)
  try {
    render(<CompositionPlayer pattern={pattern}/>)
    fireEvent.click(screen.getByRole('button',{name:/Replay locally/}));await act(async()=>{})
    expect(engine.start).toHaveBeenLastCalledWith(pattern,0)
    fireEvent.change(screen.getByRole('slider',{name:'Playback volume'}),{target:{value:'0.25'}})
    expect(engine.volume).toHaveBeenLastCalledWith(0.25)
    expect(network).not.toHaveBeenCalled()
  } finally {vi.unstubAllGlobals()}
})

it('does not start an already-finished shared occurrence after a late unlock',async()=>{
  render(<CompositionPlayer pattern={pattern} sharedStart={start} sharedEnd={end} serverNow={()=>50_000}/>)
  fireEvent.click(screen.getByRole('button',{name:/Enable audio/}));await act(async()=>{})
  expect(engine.start).not.toHaveBeenCalled()
  expect(screen.getByRole('alert').textContent).toContain('Shared listening has ended')
})
