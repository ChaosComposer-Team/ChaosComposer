import { useEffect, useRef, useState } from 'react'

export default function VoiceRecorder({ids, locked, upload, onAdd, onRemove}: {
  ids:string[]; locked:boolean; upload:(blob:Blob,signal:AbortSignal)=>Promise<string>;
  onAdd:(id:string)=>void; onRemove:(id:string)=>void
}) {
  const [recording,setRecording] = useState(false)
  const [pending,setPending] = useState(false)
  const [preview,setPreview] = useState<{blob:Blob;url:string}|null>(null)
  const [error,setError] = useState('')
  const media = useRef<MediaRecorder|null>(null)
  const stream = useRef<MediaStream|null>(null)
  const timer = useRef<ReturnType<typeof setTimeout>|null>(null)
  const controller = useRef<AbortController|null>(null)
  const mounted = useRef(true)
  const lockedRef = useRef(locked)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      controller.current?.abort()
      if (timer.current) clearTimeout(timer.current)
      if (media.current?.state === 'recording') media.current.stop()
      stream.current?.getTracks().forEach(track=>track.stop())
    }
  },[])
  useEffect(() => {
    lockedRef.current = locked
    if (locked) {
      controller.current?.abort()
      if (media.current?.state === 'recording') media.current.stop()
    }
  }, [locked])
  useEffect(()=>()=>{if(preview) URL.revokeObjectURL(preview.url)},[preview])
  async function start() {
    if (locked || pending || recording || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('Microphone recording is not available in this browser.'); return
    }
    setPending(true); setError(''); setPreview(null)
    try {
      const input = await navigator.mediaDevices.getUserMedia({audio:true})
      if (!mounted.current || lockedRef.current) {input.getTracks().forEach(t=>t.stop());return}
      stream.current = input
      const mime = ['audio/webm','audio/ogg','audio/mp4'].find(type=>MediaRecorder.isTypeSupported(type))
      if (!mime) throw new Error('No supported recording format.')
      const recorder = new MediaRecorder(input,{mimeType:mime})
      media.current = recorder
      const chunks:Blob[]=[]
      recorder.ondataavailable = event => {if(event.data.size) chunks.push(event.data)}
      recorder.onstop = () => {
        input.getTracks().forEach(t=>t.stop())
        if(timer.current) clearTimeout(timer.current)
        if (!mounted.current) return
        setRecording(false)
        if (lockedRef.current) return
        const blob = new Blob(chunks,{type:mime})
        if(!blob.size || blob.size > 2*1024*1024) {setError('Recording is empty or too large.');return}
        setPreview({blob,url:URL.createObjectURL(blob)})
      }
      recorder.start()
      setRecording(true)
      timer.current=setTimeout(()=>{if(recorder.state==='recording')recorder.stop()},10000)
    } catch(cause) {stream.current?.getTracks().forEach(t=>t.stop());if(mounted.current)setError(cause instanceof Error?cause.message:'Microphone unavailable.')}
    finally {if(mounted.current)setPending(false)}
  }
  async function add() {
    if (!preview || locked || pending || ids.length>=4) return
    const request=new AbortController();controller.current=request;setPending(true)
    try {const id=await upload(preview.blob,AbortSignal.any([request.signal,AbortSignal.timeout(20000)]))
      if(!request.signal.aborted && !lockedRef.current){onAdd(id);setPreview(null)}
    } catch(cause){if(!request.signal.aborted)setError(cause instanceof Error?cause.message:'Upload failed.')}
    finally{if(mounted.current)setPending(false);controller.current=null}
  }
  return <section className="voice-recordings" aria-label="Voice recordings">
    <h2>Voice recordings</h2>
    <p>Record up to 10 seconds. Recordings are shared with players in this musical chain.</p>
    <div className="transport">
      <button disabled={locked || pending || recording || ids.length>=4} onClick={()=>void start()}>Record microphone</button>
      <button disabled={!recording} onClick={()=>{if(media.current?.state==='recording')media.current.stop()}}>Stop recording</button>
      {preview && <><audio controls src={preview.url}/><button disabled={locked||pending} onClick={()=>void add()}>Add recording</button>
        <button disabled={pending} onClick={()=>setPreview(null)}>Discard recording</button></>}
    </div>
    {ids.map((id,index)=><div key={id}>Recording {index+1} <button disabled={locked||pending} onClick={()=>onRemove(id)}>Remove recording {index+1}</button></div>)}
    {error && <p role="alert">{error}</p>}
  </section>
}
