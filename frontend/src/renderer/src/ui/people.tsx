// People pictures, like the round photos in a chat app: initials on a colour
// that is always the same for the same person, with a small badge for the role.
import type { ReactNode } from 'react'
import { Icon } from './icons'

const COLOURS = ['#23408f', '#1c7c54', '#b3372a', '#8a5a00', '#5b3f99', '#0f6f7a', '#8c3b6e', '#4c5369', '#a0522d', '#2b6cb0', '#6b7a1f']

const BADGE: Record<string, string> = {
  vendor: 'shop',
  architect: 'drafting',
  labour: 'hardhat',
  quality_checker: 'shield',
  coordinator: 'headset',
  family: 'heart',
  customer: 'house'
}

function hash(text: string): number {
  let h = 0
  for (let i = 0; i < text.length; i++) h = (h * 131 + text.charCodeAt(i)) >>> 0
  return h
}

export function initials(name: string): string {
  const words = name.replace(/\b(and|team|sri)\b/gi, ' ').split(/\s+/).filter(Boolean)
  // one word: first two letters, so "Selvam" and "Subramanian" do not both become "S"
  if (words.length === 1) return words[0].slice(0, 1).toUpperCase() + words[0].slice(1, 2).toLowerCase()
  return ((words[0]?.[0] ?? '?') + (words[1]?.[0] ?? '')).toUpperCase()
}

export function Avatar({ id, name, role, size = 44 }: { id: string; name: string; role?: string; size?: number }): ReactNode {
  const badge = role ? BADGE[role] : undefined
  return (
    <span className="avatar" style={{ width: size, height: size, background: COLOURS[hash(id || name) % COLOURS.length], fontSize: Math.round(size * 0.4) }} title={name}>
      {initials(name)}
      {badge && (
        <span className="avatar-badge" style={{ width: Math.round(size * 0.46), height: Math.round(size * 0.46) }}>
          <Icon name={badge} size={Math.round(size * 0.28)} />
        </span>
      )}
    </span>
  )
}

/** "Not assigned yet": an empty round place holder with a question mark. */
export function NoAvatar({ size = 44 }: { size?: number }): ReactNode {
  return (
    <span className="avatar empty" style={{ width: size, height: size }}>
      <Icon name="person" size={Math.round(size * 0.5)} />
    </span>
  )
}

export function AvatarStack({ people, size = 30 }: { people: { id: string; name: string; role?: string }[]; size?: number }): ReactNode {
  if (people.length === 0) return null
  return (
    <span className="avatar-stack">
      {people.slice(0, 3).map((p) => (
        <Avatar key={p.id} id={p.id} name={p.name} size={size} />
      ))}
      {people.length > 3 && <span className="avatar more" style={{ width: size, height: size, fontSize: Math.round(size * 0.4) }}>+{people.length - 3}</span>}
    </span>
  )
}
