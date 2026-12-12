import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Language, Project, VoiceStatus } from '@shared/types'
import { t } from '@shared/strings'
import type { Viewer } from '@shared/engine/selectors'
import { interpret, QUICK_COMMANDS, type AssistantPlace, type AssistantReply } from '@shared/assistant'
import { FEATURES } from '@shared/features'
import { useStore } from '../store'
import { port } from '../port'
import { Icon } from '@ui/icons'
import { VoiceBar } from '@ui/voice'

/** listening: waiting for words. thinking: working out the answer. speaking: the answer is on screen (and read out). */
type HelperState = 'listening' | 'thinking' | 'speaking'

interface Answer {
  reply: AssistantReply
  text: string
  tone: 'ok' | 'error' | 'plain'
}

/** how long "Thinking..." shows, so people see their words were taken */
const THINK_MS = 900

/**
 * The floating microphone button, on every tab. It opens the INIHOME Helper.
 */
export function AssistantButton({ onOpen }: { onOpen: () => void }): ReactNode {
  if (!FEATURES.voice) return null
  return (
    <button className="assistant-fab" data-assistant aria-label={t('assistant.open')} onClick={onOpen}>
      <Icon name="mic" size={28} />
    </button>
  )
}

/** Reads the answer out loud where the computer can; silent otherwise. */
function speak(text: string, language: Language): void {
  try {
    const synth = window.speechSynthesis
    if (!synth) return
    synth.cancel()
    const said = new SpeechSynthesisUtterance(text)
    said.lang = language === 'ta' ? 'ta-IN' : 'en-IN'
    said.rate = 0.95
    synth.speak(said)
  } catch {
    // no voice on this computer: the answer is on screen anyway
  }
}

function hush(): void {
  try {
    window.speechSynthesis?.cancel()
  } catch {
    // nothing to stop
  }
}

/**
 * INIHOME Helper: a full screen with one glowing orb. Speak (when speech-to-text is
 * set up on this computer), type, or tap a suggestion. The orb shows Listening,
 * Thinking, then Speaking with the answer in a card. Answers come from the workflow
 * file; reminders and bookings are saved through the normal actions.
 */
export function AssistantSheet({ project, viewer, language, onGo, onClose }: { project: Project; viewer: Viewer; language: Language; onGo: (place: AssistantPlace) => void; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [state, setState] = useState<HelperState>('listening')
  const [text, setText] = useState('')
  const [said, setSaid] = useState('')
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [declined, setDeclined] = useState(false)
  const [saving, setSaving] = useState(false)
  const [voice, setVoice] = useState<VoiceStatus | null>(null)
  const live = useRef(true)
  const timers = useRef<ReturnType<typeof setTimeout>[]>([])
  // the parent hands a new onClose on every render; the effect below must run once
  const close = useRef(onClose)
  close.current = onClose

  useEffect(() => {
    live.current = true
    void port
      .voiceStatus()
      .then((v) => live.current && setVoice(v))
      .catch(() => live.current && setVoice({ ready: false, message: t('errors.voice_not_set_up.message'), next_step: t('errors.voice_not_set_up.next') }))
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') close.current()
    }
    window.addEventListener('keydown', onKey)
    const pending = timers.current
    return () => {
      live.current = false
      pending.forEach(clearTimeout)
      window.removeEventListener('keydown', onKey)
      hush()
    }
  }, [])


  const later = (ms: number, fn: () => void): void => {
    timers.current.push(setTimeout(() => live.current && fn(), ms))
  }

  async function ask(words: string): Promise<void> {
    const asked = words.trim()
    if (!asked || !data || state === 'thinking') return
    hush()
    setText('')
    setSaid(asked)
    setAnswer(null)
    setDeclined(false)
    setState('thinking')
    await new Promise((resolve) => later(THINK_MS, () => resolve(null)))
    if (!live.current) return
    const reply = interpret(asked, { data, project, viewer, now: now.toISOString() })
    let next: Answer
    if (reply.action) {
      const result = await dispatch(reply.action)
      if (!live.current) return
      next = result.ok
        ? { reply, text: `${reply.say} ${reply.done ?? ''}`.trim(), tone: 'ok' }
        : { reply: { ...reply, items: undefined, lines: [], followUp: undefined }, text: `${result.error.message} ${result.error.next_step}`, tone: 'error' }
    } else next = { reply, text: reply.say, tone: 'plain' }
    setAnswer(next)
    setState('speaking')
    speak([next.text, ...(next.reply.items?.map((i) => i.text) ?? next.reply.lines), next.reply.followUp?.ask ?? ''].filter(Boolean).join('. '), language)
    if (reply.go) {
      const place = reply.go
      // let the answer show for a moment, then go there
      later(1400, () => onGo(place))
    }
  }

  async function remind(): Promise<void> {
    const offer = answer?.reply.followUp
    if (!offer) return
    setSaving(true)
    const result = await dispatch(offer.action, offer.done)
    if (!live.current) return
    setSaving(false)
    if (result.ok) onClose()
  }

  const status = state === 'listening' ? t('assistant.listening') : state === 'thinking' ? t('assistant.thinking') : t('assistant.speaking')
  const reply = answer?.reply
  const offer = reply?.followUp && !declined ? reply.followUp : null

  return (
    <div className={`helper ${state} ${answer ? 'answered' : ''}`} role="dialog" aria-modal="true" aria-label={t('assistant.title')} data-helper data-state={state}>
      <header className="helper-head">
        <span aria-hidden="true" />
        <h1>{t('assistant.title')}</h1>
        <button className="helper-close" data-helper-close aria-label={t('common.close')} onClick={onClose}>
          <Icon name="close" size={22} />
        </button>
      </header>

      <p className="helper-status" data-helper-status aria-live="polite">{status}</p>

      <div className="orb-stage" data-orb aria-hidden="true">
        <span className="ring r1" />
        <span className="ring r2" />
        <span className="ring r3" />
        <span className="dots">
          {Array.from({ length: 8 }, (_, i) => (
            <i key={i} style={{ transform: `rotate(${i * 45}deg) translateY(-78px)`, animationDelay: `${i * 0.11}s` }} />
          ))}
        </span>
        <span className="orb">
          <span className="orb-shine" />
          <Icon name="mic" size={34} />
        </span>
      </div>

      <p className="helper-said" data-helper-said>
        {said ? `“${said}”` : voice?.ready ? t('assistant.idle_hint_voice') : t('assistant.idle_hint')}
      </p>

      <div className="helper-body">
        {answer && reply && (
          <div className={`helper-card ${answer.tone}`} data-helper-answer>
            <p className="hc-say">{answer.text}</p>
            {reply.items && reply.items.length > 0 ? (
              <ul className="hc-items">
                {reply.items.map((item, i) => (
                  <li key={i}>
                    <span className="hc-icon" aria-hidden="true">{item.icon}</span>
                    {item.text}
                  </li>
                ))}
              </ul>
            ) : (
              reply.lines.length > 0 && (
                <ul className="hc-lines">
                  {reply.lines.map((line, i) => <li key={i}>{line}</li>)}
                </ul>
              )
            )}
            {offer && (
              <>
                <p className="hc-ask" data-helper-ask>{offer.ask}</p>
                <div className="hc-actions">
                  <button className="btn primary" data-remind-yes disabled={saving} onClick={() => void remind()}>{t('assistant.yes_remind')}</button>
                  <button
                    className="btn soft"
                    data-remind-no
                    onClick={() => {
                      hush()
                      setDeclined(true)
                      setState('listening')
                    }}
                  >
                    {t('assistant.no')}
                  </button>
                </div>
              </>
            )}
            {declined && <p className="small">{t('assistant.declined')}</p>}
            {!offer && reply.offers.length > 0 && (
              <div className="hc-offers">
                {reply.offers.map((o) => (
                  <button key={o.label} className="btn outline sm" data-helper-offer onClick={() => onGo(o.go)}>{o.label}</button>
                ))}
              </div>
            )}
          </div>
        )}

        {!answer && state === 'listening' && (
          <div className="helper-tries" aria-label={t('assistant.quick')}>
            <span className="tiny">{t('assistant.try')}</span>
            {QUICK_COMMANDS.map((c) => (
              <button key={c} type="button" className="try" data-quick={c} onClick={() => void ask(c)}>{c}</button>
            ))}
          </div>
        )}
        {answer && (
          <button
            type="button"
            className="link-btn ask-again"
            data-ask-again
            onClick={() => {
              hush()
              setAnswer(null)
              setSaid('')
              setState('listening')
            }}
          >
            {t('assistant.ask_again')}
          </button>
        )}
      </div>

      <form
        className="helper-bar"
        onSubmit={(e) => {
          e.preventDefault()
          void ask(text)
        }}
      >
        {voice?.ready && <VoiceBar language={language} hint={t('assistant.voice_hint')} onResult={(heard) => void ask(heard)} compact />}
        <input className="input grow" data-helper-input value={text} maxLength={300} placeholder={t('assistant.type')} aria-label={t('assistant.type')} onChange={(e) => setText(e.target.value)} />
        <button className="send-btn" type="submit" data-helper-send disabled={!text.trim() || state === 'thinking'} aria-label={t('assistant.send')}>
          <Icon name="send" size={20} />
        </button>
      </form>
    </div>
  )
}
