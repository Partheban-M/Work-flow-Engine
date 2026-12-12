// Voice input: tap the microphone, speak, tap again. The recording goes to the
// main process, which turns it into text on this computer (no internet).
import { FEATURES } from '@shared/features'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import type { Language } from '@shared/types'
import { t } from '@shared/strings'
import { useStore } from '../store'
import { port } from '../port'
import { Icon } from './icons'

const RATE = 16000
const MAX_SECONDS = 30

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
export function VoiceBar(props: VoiceBarProps): ReactNode {
  return FEATURES.voice ? <VoiceBarOn {...props} /> : null
}

interface VoiceBarProps {
  language: Language
  hint: string
  onResult: (text: string, path: string) => void
  compact?: boolean
}

function VoiceBarOn({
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
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const meter = useRef<{ ctx: AudioContext; frame: number } | null>(null)
  const ring = useRef<HTMLSpanElement>(null)
  const timer = useRef<ReturnType<typeof setInterval> | null>(null)
  const live = useRef(true)

  const release = useCallback(() => {
    if (timer.current) clearInterval(timer.current)
    timer.current = null
    if (meter.current) {
      cancelAnimationFrame(meter.current.frame)
      void meter.current.ctx.close()
      meter.current = null
    }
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
      stream.current = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } })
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

    // the ring around the button grows with the loudness, so people see they are heard
    const ctx = new AudioContext()
    const analyser = ctx.createAnalyser()
    analyser.fftSize = 512
    ctx.createMediaStreamSource(stream.current).connect(analyser)
    const data = new Uint8Array(analyser.fftSize)
    const tick = (): void => {
      analyser.getByteTimeDomainData(data)
      let peak = 0
      for (const v of data) peak = Math.max(peak, Math.abs(v - 128))
      ring.current?.style.setProperty('--level', String(Math.min(1, peak / 60)))
      if (meter.current) meter.current.frame = requestAnimationFrame(tick)
    }
    meter.current = { ctx, frame: requestAnimationFrame(tick) }

    setSeconds(0)
    setHeard('')
    setPhase('listening')
    const began = Date.now()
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
          {heard && phase === 'idle' ? <span className="heard">{t('voice.heard', { text: heard })}</span> : <span className="small">{phase === 'idle' ? hint : t('voice.stop_hint')}</span>}
        </div>
      )}
    </div>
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
  if (!FEATURES.voice) return null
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
