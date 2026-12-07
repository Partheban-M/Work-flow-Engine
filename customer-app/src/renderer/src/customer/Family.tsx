import { useState, type ReactNode } from 'react'
import type { Language, Project, Task } from '@shared/types'
import { lt, options, t } from '@shared/strings'
import type { Viewer } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Field, PickOne, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Avatar } from '@ui/people'
import { VoiceBar } from '@ui/voice'

/** Add a family member or friend: a name and how they are related. No login, they just pick their name. */
export function AddPerson({ customerId, onAdded }: { customerId: string; onAdded?: (id: string) => void }): ReactNode {
  const { dispatch } = useStore()
  const [name, setName] = useState('')
  const [relation, setRelation] = useState('')
  const [busy, setBusy] = useState(false)

  async function add(): Promise<void> {
    setBusy(true)
    const result = await dispatch({ type: 'family.add', customer_id: customerId, name, relation }, t('customer.family.added', { name: name.trim() }))
    setBusy(false)
    if (result.ok) {
      setName('')
      setRelation('')
      if (result.created_id) onAdded?.(result.created_id)
    }
  }

  return (
    <div className="stack">
      <Field label={t('customer.family.name')}>
        <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <Field label={t('customer.family.relation')}>
        <PickOne options={options('relations')} value={relation} onChange={setRelation} labelOf={(v) => v} />
      </Field>
      <button type="button" className="btn outline block" disabled={busy} onClick={() => void add()}>
        <Icon name="user_plus" size={20} />
        {t('customer.family.add')}
      </button>
    </div>
  )
}

/** Hand a to-do to a family member or friend. They see it when they pick their name in this app. */
export function DelegateSheet({ project, task, viewer, language, onClose }: { project: Project; task: Task; viewer: Viewer; language: Language; onClose: () => void }): ReactNode {
  const { dispatch } = useStore()
  const [memberId, setMemberId] = useState(task.delegate?.to ?? '')
  const [note, setNote] = useState('')
  const [adding, setAdding] = useState(viewer.customer.family.length === 0)
  const [busy, setBusy] = useState(false)
  const member = viewer.customer.family.find((m) => m.id === memberId)

  async function ask(): Promise<void> {
    if (!member) return
    setBusy(true)
    const result = await dispatch(
      { type: 'todo.delegate', project_id: project.id, task_id: task.id, member_id: member.id, note },
      t('customer.family.asked_toast', { name: member.name })
    )
    setBusy(false)
    if (result.ok) onClose()
  }

  return (
    <Sheet title={t('customer.family.ask_title')} onClose={onClose}>
      <p>{t('customer.family.ask_body', { title: lt(task.title) })}</p>
      {viewer.customer.family.length > 0 && (
        <div className="people-grid">
          {viewer.customer.family.map((m) => (
            <button key={m.id} type="button" className="person-pick" aria-pressed={memberId === m.id} onClick={() => setMemberId(m.id)}>
              <Avatar id={m.id} name={m.name} role="family" size={60} />
              <span className="strong">{m.name}</span>
              <span className="small">{m.relation}</span>
            </button>
          ))}
          <button type="button" className="person-pick" aria-pressed={adding} onClick={() => setAdding(!adding)}>
            <span className="avatar empty" style={{ width: 60, height: 60 }}><Icon name="user_plus" size={28} /></span>
            <span className="strong">{t('customer.family.someone_else')}</span>
          </button>
        </div>
      )}
      {adding && (
        <div className="card">
          <AddPerson
            customerId={viewer.customer.id}
            onAdded={(id) => {
              setMemberId(id)
              setAdding(false)
            }}
          />
        </div>
      )}
      {member && (
        <>
          <Field label={t('customer.family.note', { name: member.name.split(' ')[0] })}>
            <input className="input" value={note} placeholder={t('customer.family.note_ph')} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <VoiceBar language={language} hint={t('customer.family.voice_hint')} onResult={(text) => setNote(text)} />
        </>
      )}
      <button className="btn primary block" disabled={busy || !member} onClick={() => void ask()}>
        <Icon name="users" size={20} />
        {member ? t('customer.family.ask', { name: member.name.split(' ')[0] }) : t('customer.family.pick_first')}
      </button>
      <p className="small">{t('customer.family.how')}</p>
    </Sheet>
  )
}
