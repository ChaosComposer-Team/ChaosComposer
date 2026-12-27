// Test-only browser client; uses existing APIs, connection manager and engine.
import { LobbyApi } from '../src/lobby/api'
import { GameApi } from '../src/game/api'
import type { PlayerSession, SessionState } from '../src/game/api'
import { connectLobbyRealtime } from '../src/lobby/realtime'
import { SequencerPlayer } from '../src/sequencer/audio'
import { createPattern } from '../src/sequencer/pattern'
import { insertPercussionPreset } from '../src/sequencer/presets'
import { PlaybackClock } from '../src/game/playbackClock'
import type { EndgameState } from '../src/game/endgameTypes'

const lobby = new LobbyApi('/api')
const clock = new PlaybackClock()
const element = (id: string) => document.getElementById(id)!
const report: Record<string, unknown> = {environment:navigator.userAgent,events:[],observations:[],mutations:[],playbackSteps:[],playbackStarts:0}
const epoch = () => performance.timeOrigin + performance.now()
let session: PlayerSession | null = null, room: SessionState | null = null
let stopRealtime: (() => void) | undefined, timer: ReturnType<typeof setInterval> | undefined
let online = false, reading = false, driving = false, runGame = false, reads = 0, lastRead = -Infinity
let lastOccurrence = '', lastAction = '', stopped = false
let initialising = false
const audio = new SequencerPlayer(step => {
  if (step !== null && (report.playbackSteps as unknown[]).length < 48) (report.playbackSteps as unknown[]).push({step,observedAt:epoch()})
}, () => {})
audio.setVolume(0)
function render() { element('report').textContent = JSON.stringify({...report,reads,roomCode:session?.session_code,stage:room?.status,revision:room?.state_version},null,2) }
function fail(cause: unknown) { element('status').textContent = cause instanceof Error ? cause.message : 'Probe failed'; render() }
function connect() {
  if (!session) return
  stopRealtime?.()
  stopRealtime = connectLobbyRealtime(session, {
    onRoomChanged: () => { (report.events as unknown[]).push({at:epoch()}); void refresh('signalr') },
    onConnectedChange: value => { online = value },
    onStatusChange: value => { element('status').textContent = value; render() },
  }, '/api')
}
async function init(create: boolean) {
  if (session || initialising) return
  initialising = true
  try {
    session = create ? await lobby.createRoom((element('name') as HTMLInputElement).value, 4)
      : await lobby.joinRoom((element('room') as HTMLInputElement).value, (element('name') as HTMLInputElement).value)
  } finally { initialising = false }
  ;(element('room') as HTMLInputElement).value = session.session_code
  stopped = false; connect(); await refresh('initial')
  timer = setInterval(() => { if (!online || performance.now() - lastRead >= 5000) void refresh('poll') },2000)
}
async function mutation(label: string, call: () => Promise<unknown>) {
  const sentAt = epoch(); await call()
  ;(report.mutations as unknown[]).push({label,sentAt,responseAt:epoch()}); render()
}
async function refresh(source: string) {
  if (!session || stopped || reading) return
  if (reads >= 90) { stop(); element('status').textContent='Read budget reached'; return }
  reading = true; reads++; lastRead = performance.now()
  try {
    const api = new GameApi(session, '/api')
    const latest = await lobby.getRoom(session)
    if (room && latest.state_version < room.state_version) return
    room = latest
    ;(report.observations as unknown[]).push({source,at:epoch(),revision:room.state_version,stage:room.status})
    let ending: EndgameState | undefined
    if (['listening','guessing','guess_reveal','prompt_reveal','voting','finished'].includes(room.status)) {
      const sent = performance.now(); ending = await api.getEndgame(AbortSignal.timeout(10000))
      clock.observe(ending.server_time,sent,performance.now(),ending.server_received_at)
      if (ending.stage === 'listening' && ending.playback_started_at) {
        const occurrence = `${ending.match_id}:${ending.chain?.chain_id}:${ending.playback_started_at}`
        if (lastOccurrence !== occurrence && ending.chain) {
          lastOccurrence = occurrence; report.playbackStarts = Number(report.playbackStarts) + 1
          await audio.start(ending.chain.pattern,0,undefined,{
            startAtMs:Date.parse(ending.playback_started_at),endAtMs:Date.parse(room.round_deadline!),now:()=>clock.now(),
          })
        }
      } else audio.stop()
    }
    render()
    if (runGame && !driving) await drive(api,ending)
  } catch (cause) { fail(cause) } finally { reading = false }
}
async function drive(api: GameApi, ending?: EndgameState) {
  if (!room || !session) return
  driving = true
  try {
    const me = room.players.find(player => player.player_id === session!.player_id)!
    const key = `${room.status}:${room.current_round}:${ending?.chain?.chain_id}`
    if (lastAction === key) return
    if (room.status === 'lobby' && !me.is_ready) await mutation('ready',()=>lobby.setReady(session!,true))
    else if (room.status === 'lobby' && me.is_host && room.players.length === 4 && room.players.every(player=>player.is_ready)) {
      lastAction = key; await mutation('start',()=>lobby.startGame(session!,room!.state_version))
    } else if (room.status === 'prompt_submission' && !room.prompted_player_ids.includes(session.player_id)) {
      lastAction = key; await mutation('prompt',()=>api.submitPrompt('A gentle forest sunrise',AbortSignal.timeout(60000)))
    } else if (room.status === 'composing' && !room.submitted_player_ids.includes(session.player_id)) {
      const assignment = await api.getAssignment(AbortSignal.timeout(10000)); lastAction = key
      const pattern = assignment.kind === 'pattern' ? assignment.pattern : insertPercussionPreset(createPattern(),'Four on the floor')
      await mutation('pattern',()=>api.submitPattern({chain_id:assignment.chain_id,expected_round:assignment.round,submission_id:crypto.randomUUID(),pattern},AbortSignal.timeout(10000)))
    } else if (ending?.chain) {
      const command = {chain_id:ending.chain.chain_id,expected_stage:ending.stage}
      if (ending.stage === 'listening' && me.is_host && !ending.playback_started_at) await mutation('play',()=>api.endgameAction('play',command,AbortSignal.timeout(10000)))
      else if (ending.stage === 'listening' && me.is_host && clock.now() > Date.parse(ending.playback_started_at!) + 6000) {
        lastAction = key; await mutation('advance',()=>api.endgameAction('advance',command,AbortSignal.timeout(10000)))
      } else if (ending.stage === 'guessing' && ending.can_guess && !ending.my_guess) {
        lastAction = key; await mutation('guess',()=>api.endgameAction('guess',{...command,text:'A gentle forest sunrise'},AbortSignal.timeout(10000)))
      } else if (ending.stage === 'voting') {
        if (!ending.my_favourite && ending.favourite_targets?.length) await mutation('favourite',()=>api.endgameAction('favourite',{...command,target_player_id:ending!.favourite_targets![0]},AbortSignal.timeout(10000)))
        if (!ending.my_rating) await mutation('rating',()=>api.endgameAction('rating',{...command,rating:4},AbortSignal.timeout(10000)))
      }
    }
    if (room.status === 'finished') stop()
  } finally { driving = false }
}
function stop() { stopped = true; stopRealtime?.(); clearInterval(timer); audio.dispose(); render() }
element('create').onclick=()=>void init(true).catch(fail)
element('join').onclick=()=>void init(false).catch(fail)
element('ready').onclick=()=>void mutation('toggle-ready',()=>lobby.setReady(session!,!room?.players.find(p=>p.player_id===session?.player_id)?.is_ready)).catch(fail)
element('poll').onclick=()=>{stopRealtime?.();online=false;element('status').textContent='polling only'}
element('reconnect').onclick=()=>connect()
element('game').onclick=()=>{if(runGame)return;runGame=true;void audio.start(createPattern()).then(()=>{audio.stop();void refresh('run-game')}).catch(fail)}
element('stop').onclick=()=>stop()
window.addEventListener('pagehide',stop)
setTimeout(stop,360_000)
