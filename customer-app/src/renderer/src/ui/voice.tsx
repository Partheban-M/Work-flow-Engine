// Voice input: tap the microphone, speak, tap again. The recording goes to the
// main process, which turns it into text on this computer (no internet).
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import type { Language } from '@shared/types'
import { t } from '@shared/strings'
import { useStore } from '../store'
import { port } from '../port'
import { Icon } from './icons'
import { Sheet } from './kit'

const RATE = 16000
const MAX_SECONDS = 30
const MIC_KEY = 'inihome.mic'
/** After someone has spoken, this much quiet ends the recording by itself. */
const QUIET_TO_STOP_MS = 1800
/** If no speech is heard for this long, say so and point to the microphone chooser. */
const NOTHING_HEARD_MS = 5000

function constraints(deviceId: string | null): MediaStreamConstraints {
  return {
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true, ...(deviceId ? { deviceId: { exact: deviceId } } : {}) }
  }
}

/** Opens the chosen microphone; if that one is gone (unplugged headset), falls back to the system default. */
async function openMic(deviceId: string | null = localStorage.getItem(MIC_KEY)): Promise<MediaStream> {
  try {
    return await navigator.mediaDevices.getUserMedia(constraints(deviceId))
  } catch (error) {
    if (!deviceId) throw error
    localStorage.removeItem(MIC_KEY)
    return navigator.mediaDevices.getUserMedia(constraints(null))
  }
}

/** Calls back about 16 times a second with the loudness (0 to 1). Returns a function that stops it. */
function watchLevel(stream: MediaStream, onLevel: (level: number) => void): () => void {
  const ctx = new AudioContext()
  const analyser = ctx.createAnalyser()
  analyser.fftSize = 1024
  ctx.createMediaStreamSource(stream).connect(analyser)
  const data = new Uint8Array(analyser.fftSize)
  const timer = setInterval(() => {
    analyser.getByteTimeDomainData(data)
    let peak = 0
    for (const v of data) peak = Math.max(peak, Math.abs(v - 128))
    onLevel(Math.min(1, peak / 64))
  }, 60)
  return () => {
    clearInterval(timer)
    void ctx.close()
  }
}

function toWav(samples: Float32Array): ArrayBuffer {
  const buffer = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buffer)
  const text = (offset: number, s: string): void => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i))
  }
  text(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, RATE, true)
  view.setUint32(28, RATE * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  text(36, 'data')
  view.setUint32(40, samples.length * 2, true)
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true)
  }
  return buffer
}

/** Whatever the browser recorded → 16 kHz mono WAV, the format the speech model reads. */
async function blobToWav(blob: Blob): Promise<ArrayBuffer | null> {
  const ctx = new AudioContext()
  try {
    const decoded = await ctx.decodeAudioData(await blob.arrayBuffer())
    if (decoded.duration < 0.4) return null
    const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * RATE), RATE)
    const source = offline.createBufferSource()
    source.buffer = decoded
    source.connect(offline.destination)
    source.start()
    const rendered = await offline.startRendering()
    return toWav(rendered.getChannelData(0))
  } finally {
    void ctx.close()
  }
}

type Phase = 'idle' | 'listening' | 'working'

/**
 * The microphone bar. `onResult` gets the words as text and the path of the saved recording.
 * `hint` is an example of what to say.
 */
export function VoiceBar({
  language,
  hint,
  onResult,
  compact = false
}: {
  language: Language
  hint: string
  onResult: (text: string, path: string) => void
  compact?: boolean
}): ReactNode {
  const { toast } = useStore()
  const [phase, setPhase] = useState<Phase>('idle')
  const [seconds, setSeconds] = useState(0)
  const [heard, setHeard] = useState('')
  const [nothing, setNothing] = useState(false)
  const [picking, setPicking] = useState(false)
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const meter = useRef<(() => void) | null>(null)
  const ring = useRef<HTMLSpanElement>(null)
  const timer = useRef<ReturnType<typeof setInterval> | null>(null)
  const live = useRef(true)

  const release = useCallback(() => {
    if (timer.current) clearInterval(timer.current)
    timer.current = null
    meter.current?.()
    meter.current = null
    stream.current?.getTracks().forEach((track) => track.stop())
    stream.current = null
  }, [])

  useEffect(() => {
    live.current = true
    return () => {
      live.current = false
      if (recorder.current && recorder.current.state !== 'inactive') {
        recorder.current.ondataavailable = null
        recorder.current.onstop = null
        recorder.current.stop()
      }
      release()
    }
  }, [release])

  async function start(): Promise<void> {
    const status = await port.voiceStatus()
    if (!status.ready) {
      toast(status.message, 'error', status.next_step)
      return
    }
    try {
      stream.current = await openMic()
    } catch {
      toast(t('errors.mic_unavailable.message'), 'error', t('errors.mic_unavailable.next'))
      return
    }
    const chunks: Blob[] = []
    const rec = new MediaRecorder(stream.current)
    recorder.current = rec
    rec.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data)
    rec.onstop = () => void finish(new Blob(chunks, { type: rec.mimeType }))
    rec.start()

    // The ring around the button grows with the loudness, so people see they are heard.
    // Once someone has spoken, a short quiet ends the recording: no second tap needed.
    const began = Date.now()
    let room = 0 // the room's own noise, measured in the first moments
    let loudTicks = 0
    let spokeAt = 0
    let quietSince = 0
    meter.current = watchLevel(stream.current, (level) => {
      const t = Date.now()
      ring.current?.style.setProperty('--level', String(level))
      if (t - began < 400) {
        room = Math.max(room, level)
        return
      }
      // speech is clearly louder than the room, for a few readings in a row
      loudTicks = level > Math.max(0.3, room * 2.5) ? loudTicks + 1 : 0
      if (loudTicks >= 3) {
        spokeAt = t
        quietSince = 0
        setNothing(false)
      } else if (spokeAt && loudTicks === 0) {
        quietSince = quietSince || t
        if (t - quietSince > QUIET_TO_STOP_MS) stop()
      }
      if (!spokeAt && t - began > NOTHING_HEARD_MS) setNothing(true)
    })

    setSeconds(0)
    setHeard('')
    setNothing(false)
    setPhase('listening')
    timer.current = setInterval(() => {
      const s = Math.floor((Date.now() - began) / 1000)
      setSeconds(s)
      if (s >= MAX_SECONDS) stop()
    }, 250)
  }

  function stop(): void {
    if (recorder.current && recorder.current.state !== 'inactive') recorder.current.stop()
  }

  async function finish(blob: Blob): Promise<void> {
    release()
    if (!live.current) return
    setPhase('working')
    try {
      const wav = await blobToWav(blob)
      if (!wav) {
        toast(t('errors.voice_empty.message'), 'error', t('errors.voice_empty.next'))
        return
      }
      const result = await port.transcribe(wav, language)
      if (!live.current) return
      if (result.ok) {
        setHeard(result.text)
        onResult(result.text, result.path)
      } else {
        toast(result.error.message, 'error', result.error.next_step)
      }
    } catch {
      toast(t('errors.voice_failed.message'), 'error', t('errors.voice_failed.next'))
    } finally {
      if (live.current) setPhase('idle')
    }
  }

  const label = phase === 'listening' ? t('voice.listening') : phase === 'working' ? t('voice.working') : t('voice.tap')
  return (
    <div className={`voice ${phase} ${compact ? 'compact' : ''}`}>
      <button
        type="button"
        className="mic"
        disabled={phase === 'working'}
        aria-label={phase === 'listening' ? t('voice.stop') : t('voice.tap')}
        aria-pressed={phase === 'listening'}
        onClick={() => (phase === 'listening' ? stop() : void start())}
      >
        <span className="mic-ring" ref={ring} />
        <Icon name={phase === 'listening' ? 'stop' : phase === 'working' ? 'audio' : 'mic'} size={compact ? 24 : 30} />
      </button>
      {!compact && (
        <div className="grow stack tight" style={{ gap: 2 }} aria-live="polite">
          <span className="strong">
            {label}
            {phase === 'listening' ? ` ${seconds}s` : ''}
          </span>
          {phase === 'listening' && nothing ? (
            <span className="heard">{t('voice.nothing_heard')}</span>
          ) : heard && phase === 'idle' ? (
            <span className="heard">{t('voice.heard', { text: heard })}</span>
          ) : (
            <span className="small">{phase === 'idle' ? hint : phase === 'listening' ? t('voice.stop_hint') : t('voice.wait')}</span>
          )}
        </div>
      )}
      {!compact && phase !== 'working' && (
        <button type="button" className="mic-choose" aria-label={t('voice.choose_mic')} title={t('voice.choose_mic')} onClick={() => { if (phase === 'listening') stop(); setPicking(true) }}>
          <Icon name="filter" size={20} />
        </button>
      )}
      {picking && <MicPicker onClose={() => setPicking(false)} />}
    </div>
  )
}

interface MicChoice {
  id: string
  label: string
}

/**
 * Choose which microphone the app listens to, with a live bar that moves when it hears you.
 * A PC often has several (built-in, headset); the system default is not always the one in use.
 */
export function MicPicker({ onClose }: { onClose: () => void }): ReactNode {
  const { toast } = useStore()
  const [mics, setMics] = useState<MicChoice[]>([])
  const [chosen, setChosen] = useState<string>(() => localStorage.getItem(MIC_KEY) ?? '')
  const bar = useRef<HTMLElement>(null)

  // list the microphones (names are shown once the microphone has been allowed)
  useEffect(() => {
    let live = true
    const list = async (): Promise<void> => {
      const devices = await navigator.mediaDevices.enumerateDevices()
      const inputs = devices.filter((d) => d.kind === 'audioinput' && d.deviceId !== 'default' && d.deviceId !== 'communications')
      if (live) setMics(inputs.map((d, i) => ({ id: d.deviceId, label: d.label || t('voice.mic_n', { n: i + 1 }) })))
    }
    void list()
    navigator.mediaDevices.addEventListener('devicechange', list)
    return () => {
      live = false
      navigator.mediaDevices.removeEventListener('devicechange', list)
    }
  }, [])

  // listen to the chosen microphone while this sheet is open, and move the bar
  useEffect(() => {
    let live = true
    let stream: MediaStream | null = null
    let stopMeter: (() => void) | null = null
    let shown = 0
    void openMic(chosen || null)
      .then((opened) => {
        if (!live) {
          opened.getTracks().forEach((track) => track.stop())
          return
        }
        stream = opened
        stopMeter = watchLevel(opened, (level) => {
          shown = Math.max(level, shown * 0.85) // falls back slowly, so the movement is easy to see
          bar.current?.style.setProperty('width', `${Math.round(shown * 100)}%`)
        })
      })
      .catch(() => toast(t('errors.mic_unavailable.message'), 'error', t('errors.mic_unavailable.next')))
    return () => {
      live = false
      stopMeter?.()
      stream?.getTracks().forEach((track) => track.stop())
    }
  }, [chosen, toast])

  const pick = (id: string): void => {
    if (id) localStorage.setItem(MIC_KEY, id)
    else localStorage.removeItem(MIC_KEY)
    setChosen(id)
  }

  return createPortal(
    <Sheet title={t('voice.choose_mic')} onClose={onClose}>
      <p>{t('voice.choose_mic_hint')}</p>
      <div className="mic-level" role="img" aria-label={t('voice.level')}>
        <i ref={bar} />
      </div>
      <div className="stack tight">
        {[{ id: '', label: t('voice.mic_default') }, ...mics].map((m) => (
          <button key={m.id || 'default'} type="button" className="option" aria-pressed={chosen === m.id} onClick={() => pick(m.id)}>
            <span className="radio" />
            <span className="strong">{m.label}</span>
          </button>
        ))}
      </div>
      <button type="button" className="btn primary block" onClick={onClose}>
        {t('voice.use_this_mic')}
      </button>
    </Sheet>,
    document.body
  )
}

/** Plays a saved voice message. */
export function VoiceNote({ path }: { path: string }): ReactNode {
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let on = true
    void port.readPhoto(path).then((url) => on && setSrc(url))
    return () => {
      on = false
    }
  }, [path])
  if (!src) return null
  return <audio className="voice-note" controls src={src} aria-label={t('voice.note')} />
}

/** "Still needed" line under a voice bar, so people see what they missed. */
export function Missing({ keys }: { keys: string[] }): ReactNode {
  if (keys.length === 0) return null
  return (
    <div className="missing" role="status">
      <Icon name="info" size={18} />
      <span>
        {t('voice.still_needed')} <b>{keys.map((k) => t(`details.${k}`)).join(', ')}</b>
      </span>
    </div>
  )
}
