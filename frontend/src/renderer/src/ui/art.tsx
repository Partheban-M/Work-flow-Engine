// Pictures for choices. Every option the customer can pick gets a picture:
// a drawn material sample, a paint colour, or a coloured picture tile.
// Nothing here is a photo of a real product.
import { useMemo, type ReactNode } from 'react'
import { Icon } from './icons'

type Tone = 'blue' | 'turmeric' | 'green' | 'red' | 'violet' | 'teal' | 'brown' | 'grey'

/** art name → icon and colour. Journeys and steps in the data file use these names. */
const ART: Record<string, [string, Tone]> = {
  // tracks
  construction: ['hardhat', 'blue'], loan: ['landmark', 'green'], function: ['party', 'turmeric'], home: ['house', 'blue'],
  // journeys
  build_new_house_tn: ['hardhat', 'blue'], buy_land: ['plot', 'green'], buy_used_house: ['key', 'brown'], buy_furnished_house: ['sofa', 'violet'],
  // step kinds
  approval: ['badge', 'blue'], payment: ['rupee', 'turmeric'], document: ['file', 'violet'], choice: ['palette', 'green'], work: ['hammer', 'blue'],
  supply: ['truck', 'teal'], inspection: ['shield', 'red'],
  // contact
  whatsapp: ['chat', 'green'], phone_call: ['call', 'blue'], sms: ['sms', 'violet'], email: ['mail', 'red'], in_person: ['family', 'turmeric'],
  en: ['languages', 'blue'], ta: ['languages', 'turmeric'],
  // house-warming choices
  calendar_ready: ['calendar_check', 'green'], calendar_family: ['calendar_heart', 'red'], undecided: ['help', 'grey'], family_cook: ['cooking', 'turmeric'],
  caterer: ['food', 'teal'], painter: ['roller', 'violet'],
  // vendor categories
  building_materials: ['brick', 'brown'], tiles_sanitary: ['grid', 'teal'], paints: ['roller', 'violet'], catering: ['food', 'turmeric'],
  function_services: ['tent', 'red'], architect: ['drafting', 'blue'], electrical: ['zap', 'turmeric'], plumbing: ['bath', 'teal'], wood_doors: ['door', 'brown'],
  // quick actions
  roadmap: ['map', 'blue'], book: ['calendar_check', 'green'], vendors: ['shop', 'turmeric'], change: ['edit', 'violet'], team: ['people', 'blue'], inbox: ['bell', 'red']
}

/** Pictures for the preference lists, looked up by the text shown. */
const BY_TEXT: Record<string, [string, Tone]> = {
  'Traditional Tamil': ['house', 'red'], Chettinad: ['landmark', 'turmeric'], Modern: ['building', 'blue'], 'Simple and functional': ['layers', 'teal'],
  'Not sure yet': ['help', 'grey'],
  'Teak wood doors': ['door', 'brown'], 'UPVC windows': ['wind', 'teal'], 'Exposed brick': ['brick', 'red'], 'Mangalore roof tiles': ['house', 'brown'],
  'Stay within budget': ['piggy', 'green'], 'Finish on time': ['timer', 'blue'], 'Good ventilation': ['fan', 'teal'], Vastu: ['compass', 'turmeric'],
  'Low maintenance': ['wrench', 'grey'], 'Energy saving': ['sun', 'turmeric'], 'Space for parents': ['armchair', 'violet']
}

/** Material samples for names that are materials. */
const SWATCH_BY_TEXT: Record<string, string> = {
  'Athangudi tiles': 'athangudi', 'Vitrified tiles': 'vitrified', Granite: 'granite', Marble: 'marble'
}

const TYPICAL: Record<string, { pattern: string; colour_hex: string; seed: number }> = {
  marble: { pattern: 'veined', colour_hex: '#f1eee8', seed: 11 },
  granite: { pattern: 'speckled', colour_hex: '#3a3d45', seed: 7 },
  vitrified: { pattern: 'plain', colour_hex: '#e6dccb', seed: 3 },
  athangudi: { pattern: 'athangudi', colour_hex: '#b3372a', seed: 5 }
}

export function artFor(nameOrText: string): string {
  if (nameOrText in ART) return nameOrText
  if (nameOrText in SWATCH_BY_TEXT) return `swatch:${SWATCH_BY_TEXT[nameOrText]}`
  if (nameOrText in BY_TEXT) return `text:${nameOrText}`
  return ''
}

/** One picture. `name` is an art name, "swatch:marble", "shade:#aabbcc" or "text:Label". */
export function Art({ name, size = 48 }: { name: string; size?: number }): ReactNode {
  if (name.startsWith('swatch:')) {
    const sample = TYPICAL[name.slice(7)] ?? TYPICAL.vitrified
    return <Swatch {...sample} size={size} />
  }
  if (name.startsWith('shade:')) return <Swatch pattern="shade" colour_hex={name.slice(6)} seed={1} size={size} />
  const [icon, tone] = (name.startsWith('text:') ? BY_TEXT[name.slice(5)] : ART[name]) ?? ['spark', 'grey']
  return (
    <span className={`art ${tone}`} style={{ width: size, height: size }}>
      <Icon name={icon} size={Math.round(size * 0.56)} />
    </span>
  )
}

// ---- drawn material samples ------------------------------------------------

function rng(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let x = Math.imul(a ^ (a >>> 15), 1 | a)
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296
  }
}

export function seedOf(id: string): number {
  let h = 2166136261
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619)
  return h >>> 0
}

function shift(hex: string, amount: number): string {
  const n = parseInt(hex.slice(1), 16)
  const c = (v: number): string => Math.max(0, Math.min(255, Math.round(v + amount))).toString(16).padStart(2, '0')
  return `#${c((n >> 16) & 255)}${c((n >> 8) & 255)}${c(n & 255)}`
}

const isDark = (hex: string): boolean => {
  const n = parseInt(hex.slice(1), 16)
  return ((n >> 16) & 255) * 0.3 + ((n >> 8) & 255) * 0.59 + (n & 255) * 0.11 < 120
}

const ATHANGUDI_PAIRS = ['#f2b705', '#1c7c54', '#23408f', '#f4ede0', '#161b2e', '#b3372a']

function drawing(pattern: string, base: string, seed: number): ReactNode {
  const r = rng(seed)
  const dark = isDark(base)
  const vein = shift(base, dark ? 70 : -55)
  const soft = shift(base, dark ? 30 : -22)
  if (pattern === 'veined') {
    const veins = Array.from({ length: 4 }, (_, i) => {
      const y = r() * 100
      return <path key={i} d={`M-5 ${y} C ${20 + r() * 20} ${y + (r() - 0.5) * 60}, ${55 + r() * 20} ${y + (r() - 0.5) * 70}, 105 ${y + (r() - 0.5) * 80}`} stroke={i % 2 ? soft : vein} strokeWidth={0.6 + r() * 1.8} fill="none" opacity={0.35 + r() * 0.4} />
    })
    return <>{veins}</>
  }
  if (pattern === 'speckled') {
    return (
      <>
        {Array.from({ length: 70 }, (_, i) => (
          <circle key={i} cx={r() * 100} cy={r() * 100} r={0.8 + r() * 2.4} fill={i % 3 === 0 ? shift(base, 90) : i % 3 === 1 ? shift(base, -60) : shift(base, 40)} opacity={0.5 + r() * 0.4} />
        ))}
      </>
    )
  }
  if (pattern === 'athangudi') {
    const a = ATHANGUDI_PAIRS[Math.floor(r() * ATHANGUDI_PAIRS.length)]
    const b = ATHANGUDI_PAIRS[Math.floor(r() * ATHANGUDI_PAIRS.length)]
    const style = Math.floor(r() * 3)
    return (
      <>
        <rect x="6" y="6" width="88" height="88" fill="none" stroke={a} strokeWidth="5" />
        {style === 0 && <path d="M50 14L86 50L50 86L14 50Z" fill={b} stroke={a} strokeWidth="3" />}
        {style === 1 && [0, 45, 90, 135].map((deg) => <ellipse key={deg} cx="50" cy="50" rx="34" ry="11" fill={b} opacity="0.9" transform={`rotate(${deg} 50 50)`} />)}
        {style === 2 && <><circle cx="50" cy="50" r="32" fill={b} /><path d="M50 18V82M18 50H82" stroke={base} strokeWidth="6" /></>}
        <circle cx="50" cy="50" r="9" fill={a} />
      </>
    )
  }
  if (pattern === 'rough') {
    return (
      <>
        {Array.from({ length: 9 }, (_, i) => {
          const x = r() * 100
          const y = r() * 100
          return <path key={i} d={`M${x} ${y}l${10 + r() * 22} ${(r() - 0.5) * 12}l${(r() - 0.5) * 12} ${10 + r() * 20}l-${10 + r() * 20} ${(r() - 0.5) * 10}Z`} fill={i % 2 ? soft : shift(base, dark ? 16 : -10)} opacity="0.55" />
        })}
      </>
    )
  }
  if (pattern === 'wood') {
    return (
      <>
        {[0, 25, 50, 75].map((y, i) => (
          <g key={y}>
            <rect x="0" y={y} width="100" height="25" fill={shift(base, (i % 2 ? -1 : 1) * (6 + r() * 10))} />
            <path d={`M0 ${y + 8 + r() * 4}C30 ${y + 4 + r() * 6} 60 ${y + 16 + r() * 6} 100 ${y + 9 + r() * 6}`} stroke={vein} strokeWidth="0.8" fill="none" opacity="0.45" />
            <line x1={20 + r() * 60} y1={y} x2={20 + r() * 60} y2={y + 25} stroke={vein} strokeWidth="0.7" opacity="0.5" />
          </g>
        ))}
      </>
    )
  }
  if (pattern === 'plain') {
    return <path d="M50 0V100M0 50H100" stroke={soft} strokeWidth="1.4" opacity="0.8" />
  }
  return null
}

/** A drawn sample of a material or a paint colour. The same item always draws the same way. */
export function Swatch({ pattern, colour_hex, seed, size, fill = false }: { pattern: string; colour_hex: string; seed: number; size?: number; fill?: boolean }): ReactNode {
  const body = useMemo(() => drawing(pattern, colour_hex, seed), [pattern, colour_hex, seed])
  return (
    <svg className={`swatch ${fill ? 'fill' : ''}`} viewBox="0 0 100 100" width={fill ? undefined : size} height={fill ? undefined : size} preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <rect width="100" height="100" fill={colour_hex} />
      {body}
      <rect width="100" height="100" fill="url(#swatch-shine)" />
    </svg>
  )
}

/** One shared gradient for the light falling across every sample. Rendered once per app. */
export function SwatchDefs(): ReactNode {
  return (
    <svg width="0" height="0" style={{ position: 'absolute' }} aria-hidden="true">
      <defs>
        <linearGradient id="swatch-shine" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#fff" stopOpacity="0.22" />
          <stop offset="0.5" stopColor="#fff" stopOpacity="0" />
          <stop offset="1" stopColor="#000" stopOpacity="0.1" />
        </linearGradient>
      </defs>
    </svg>
  )
}

/** Big picture choices: picture on top, words below, a tick on the chosen one. */
export function PictureTiles<T extends string>({
  options,
  value,
  onChange,
  labelOf,
  artOf,
  hintOf,
  columns
}: {
  options: readonly T[]
  value: T[] | T | ''
  onChange: (next: T) => void
  labelOf: (v: T) => string
  artOf: (v: T) => string
  hintOf?: (v: T) => string
  columns?: number
}): ReactNode {
  const on = (o: T): boolean => (Array.isArray(value) ? value.includes(o) : value === o)
  return (
    <div className="tiles" style={columns ? { gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` } : undefined}>
      {options.map((o) => (
        <button key={o} type="button" className="tile-pick" aria-pressed={on(o)} onClick={() => onChange(o)}>
          <span className="tile-art">{artOf(o) ? <Art name={artOf(o)} size={56} /> : <Art name="" size={56} />}</span>
          <span className="tile-label">{labelOf(o)}</span>
          {hintOf && hintOf(o) && <span className="tile-hint">{hintOf(o)}</span>}
          <span className="tile-check"><Icon name="check" size={16} /></span>
        </button>
      ))}
    </div>
  )
}
