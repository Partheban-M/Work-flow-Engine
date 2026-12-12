import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Language, Project, VoiceStatus } from '@shared/types'
import { t } from '@shared/strings'
import type { Viewer } from '@shared/engine/selectors'
import { interpret, QUICK_COMMANDS, type AssistantPlace, type AssistantReply } from '@shared/assistant'
import { FEATURES } from '@shared/features'
import { useStore } from '../store'
import { port } from '../port'
import { Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { VoiceBar } from '@ui/voice'

interface Turn {
  id: number
  from: 'you' | 'assistant'
  text: string
  lines?: string[]
  offers?: AssistantReply['offers']
  tone?: 'ok' | 'error'
}

/**
 * The floating assistant button, on every tab. Speak (when speech-to-text is set
 * up on this computer) or type, or tap a quick command. Answers come from the
 * workflow file; reminders and bookings are saved through the normal actions.
 */
export function AssistantButton({ onOpen }: { onOpen: () => void }): ReactNode {
  if (!FEATURES.voice) return null
  return (
    <button className="assistant-fab" data-assistant aria-label={t('assistant.open')} onClick={onOpen}>
      <Icon name="mic" size={28} />
    </button>
  )
}

export function AssistantSheet({ project, viewer, language, onGo, onClose }: { project: Project; viewer: Viewer; language: Language; onGo: (place: AssistantPlace) => void; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [text, setText] = useState('')
  const [voice, setVoice] = useState<VoiceStatus | null>(null)
  const [turns, setTurns] = useState<Turn[]>([{ id: 0, from: 'assistant', text: t('assistant.hello', { name: viewer.name.split(' ')[0] }) }])
  const end = useRef<HTMLDivElement>(null)
  const counter = useRef(1)

  useEffect(() => {
    void port.voiceStatus().then(setVoice).catch(() => setVoice({ ready: false, message: t('errors.voice_not_set_up.message'), next_step: t('errors.voice_not_set_up.next') }))
  }, [])
  useEffect(() => {
    // scrollIntoView returns a promise in newer Chromium; an effect must not return it
    void end.current?.scrollIntoView({ block: 'end' })
  }, [turns.length])

  const add = (turn: Omit<Turn, 'id'>): void => setTurns((list) => [...list, { ...turn, id: counter.current++ }])

  async function ask(said: string): Promise<void> {
    const words = said.trim()
    if (!words || !data) return
    setText('')
    add({ from: 'you', text: words })
    const reply = interpret(words, { data, project, viewer, now: now.toISOString() })
    if (reply.action) {
      const result = await dispatch(reply.action)
      if (result.ok) add({ from: 'assistant', text: `${reply.say} ${reply.done ?? ''}`.trim(), lines: reply.lines, offers: reply.offers, tone: 'ok' })
      else add({ from: 'assistant', text: `${result.error.message} ${result.error.next_step}`, offers: reply.offers, tone: 'error' })
      return
    }
    add({ from: 'assistant', text: reply.say, lines: reply.lines, offers: reply.offers })
    if (reply.go) {
      const place = reply.go
      // let the answer show for a moment, then go there
      setTimeout(() => onGo(place), 600)
    }
  }

  return (
    <Sheet title={t('assistant.title')} onClose={onClose} className="assistant">
      <div className="chat" aria-live="polite" data-assistant-log>
        {turns.map((turn) => (
          <div key={turn.id} className={`bubble ${turn.from === 'you' ? 'mine' : ''} ${turn.tone === 'error' ? 'error' : ''}`} data-turn={turn.from}>
            <span>{turn.text}</span>
            {turn.lines && turn.lines.length > 0 && (
              <ul className="plain small">
                {turn.lines.map((line, i) => <li key={i}>{line}</li>)}
              </ul>
            )}
            {turn.offers && turn.offers.length > 0 && (
              <span className="row wrap" style={{ gap: 6 }}>
                {turn.offers.map((o) => (
                  <button key={o.label} className="btn outline sm" onClick={() => onGo(o.go)}>{o.label}</button>
                ))}
              </span>
            )}
          </div>
        ))}
        <div ref={end} />
      </div>

      <div className="picks scroll" aria-label={t('assistant.quick')}>
        {QUICK_COMMANDS.map((c) => (
          <button key={c} type="button" className="pick" data-quick={c} onClick={() => void ask(c)}>{c}</button>
        ))}
      </div>

      {voice?.ready ? (
        <VoiceBar language={language} hint={t('assistant.voice_hint')} onResult={(said) => void ask(said)} />
      ) : (
        voice && (
          <p className="small" data-voice-fallback>
            <Icon name="mic" size={16} /> {t('assistant.no_mic')} {voice.next_step}
          </p>
        )
      )}

      <form
        className="row"
        style={{ position: 'sticky', bottom: 0, background: 'var(--surface)', paddingTop: 8 }}
        onSubmit={(e) => {
          e.preventDefault()
          void ask(text)
        }}
      >
        <input className="input grow" value={text} maxLength={300} placeholder={t('assistant.type')} aria-label={t('assistant.type')} onChange={(e) => setText(e.target.value)} />
        <button className="btn primary" type="submit" disabled={!text.trim()}>
          <Icon name="send" size={20} />
          {t('assistant.send')}
        </button>
      </form>
    </Sheet>
  )
}
