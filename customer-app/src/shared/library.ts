// The big sample product library (thousands of items) used when a customer
// chooses flooring, paint and similar things.
//
// Every item is a SAMPLE: the names are numbered placeholders, not real
// products, and there are no prices. It is written to
// data/product_library.json on first start. Replace that file with a real list
// (same fields) and the screens show it without any code change.
import type { LibraryItem, PickedItem } from './types'

/** Small repeatable random generator, so the same sample library is built every time. */
function rng(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let x = Math.imul(a ^ (a >>> 15), 1 | a)
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296
  }
}

function hsl(h: number, s: number, l: number): string {
  const sat = s / 100
  const light = l / 100
  const k = (n: number): number => (n + h / 30) % 12
  const a = sat * Math.min(light, 1 - light)
  const f = (n: number): string => {
    const c = light - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)))
    return Math.round(c * 255).toString(16).padStart(2, '0')
  }
  return `#${f(0)}${f(8)}${f(4)}`
}

interface Colour {
  name: string
  h: number
  s: number
  l: number
}

const C = (name: string, h: number, s: number, l: number): Colour => ({ name, h, s, l })

const STONE: Colour[] = [
  C('White', 40, 12, 92), C('Ivory', 44, 38, 86), C('Beige', 36, 34, 74), C('Grey', 215, 8, 62),
  C('Black', 220, 10, 16), C('Brown', 24, 38, 36), C('Green', 150, 26, 36), C('Pink', 8, 42, 78), C('Red', 6, 52, 40), C('Blue', 212, 34, 44)
]

interface TypeSpec {
  type: string
  word: string
  pattern: string
  colours: Colour[]
  finishes: string[]
  sizes: string[]
  variants: number
}

const FLOORING: TypeSpec[] = [
  { type: 'Marble', word: 'marble', pattern: 'veined', colours: STONE.slice(0, 8), finishes: ['Polished', 'Honed', 'Leather'], sizes: ['2 ft x 2 ft', '4 ft x 2 ft', 'Full slab'], variants: 6 },
  { type: 'Granite', word: 'granite', pattern: 'speckled', colours: [STONE[4], STONE[3], STONE[8], STONE[5], STONE[6], STONE[9], STONE[1], STONE[7]], finishes: ['Polished', 'Flamed', 'Leather'], sizes: ['2 ft x 2 ft', '4 ft x 2 ft', 'Full slab'], variants: 6 },
  { type: 'Vitrified tiles', word: 'vitrified tile', pattern: 'veined', colours: STONE.slice(0, 8), finishes: ['Glossy', 'Matt', 'Satin'], sizes: ['2 ft x 2 ft', '2 ft x 4 ft', '4 ft x 4 ft'], variants: 7 },
  { type: 'Ceramic tiles', word: 'ceramic tile', pattern: 'plain', colours: STONE, finishes: ['Glossy', 'Matt'], sizes: ['1 ft x 1 ft', '2 ft x 1 ft', '2 ft x 2 ft'], variants: 6 },
  { type: 'Athangudi tiles', word: 'Athangudi tile', pattern: 'athangudi', colours: [C('Red', 6, 62, 42), C('Yellow', 44, 86, 54), C('Green', 150, 44, 34), C('Blue', 222, 56, 40), C('Black', 220, 10, 16), C('White', 44, 30, 90)], finishes: ['Hand polished'], sizes: ['8 in x 8 in', '10 in x 10 in'], variants: 22 },
  { type: 'Natural stone', word: 'natural stone', pattern: 'rough', colours: [STONE[3], STONE[4], STONE[5], STONE[2], STONE[6], STONE[8]], finishes: ['Natural', 'Honed', 'Polished'], sizes: ['2 ft x 2 ft', '2 ft x 1 ft'], variants: 8 },
  { type: 'Wooden flooring', word: 'wooden floor', pattern: 'wood', colours: [C('Light brown', 30, 44, 60), C('Honey', 34, 60, 50), C('Brown', 24, 46, 36), C('Dark brown', 20, 40, 22), C('Grey', 30, 8, 52)], finishes: ['Matt', 'Satin'], sizes: ['Plank', 'Wide plank'], variants: 18 }
]

const PAINT_FAMILIES: [string, number][] = [
  ['Yellow', 48], ['Orange', 28], ['Red', 4], ['Pink', 338], ['Purple', 276], ['Blue', 214], ['Sea green', 178], ['Green', 124], ['Brown', 26]
]

const pad = (n: number): string => String(n).padStart(4, '0')

/** Builds the sample library. Same result every time. */
export function buildSampleLibrary(): LibraryItem[] {
  const out: LibraryItem[] = []
  const rand = rng(20261207)

  for (const spec of FLOORING) {
    let n = 0
    for (const colour of spec.colours) {
      for (const finish of spec.finishes) {
        for (const size of spec.sizes) {
          for (let v = 0; v < spec.variants; v++) {
            n += 1
            const seed = Math.floor(rand() * 1e9)
            const h = (colour.h + (rand() - 0.5) * 14 + 360) % 360
            const s = Math.max(2, Math.min(90, colour.s + (rand() - 0.5) * 16))
            const l = Math.max(10, Math.min(95, colour.l + (rand() - 0.5) * 10))
            out.push({
              id: `lib_${spec.word.toLowerCase().replace(/[^a-z]+/g, '_')}_${pad(n)}`,
              category: 'flooring',
              type: spec.type,
              name: `Sample ${spec.word} ${pad(n)}`,
              colour: colour.name,
              colour_hex: hsl(h, s, l),
              pattern: spec.pattern,
              finish,
              size,
              seed,
              price: null,
              price_label: 'sample'
            })
          }
        }
      }
    }
  }

  // Paint shades: a grid of lightness and strength for each colour family, plus whites and greys.
  let shade = 0
  const paint = (type: string, colour: string, hex: string, finish: string): void => {
    shade += 1
    out.push({
      id: `lib_shade_${pad(shade)}`,
      category: 'paint',
      type,
      name: `Sample shade ${pad(shade)}`,
      colour,
      colour_hex: hex,
      pattern: 'shade',
      finish,
      size: '',
      seed: shade,
      price: null,
      price_label: 'sample'
    })
  }
  for (const type of ['Inside walls', 'Outside walls']) {
    const finishes = type === 'Inside walls' ? ['Matt', 'Soft sheen'] : ['Matt']
    for (const finish of finishes) {
      for (let i = 0; i < 16; i++) paint(type, 'White and cream', hsl(40 + (i % 4) * 6, 10 + Math.floor(i / 4) * 12, 95 - (i % 4) * 2), finish)
      for (let i = 0; i < 12; i++) paint(type, 'Grey', hsl(210 + (i % 3) * 14, 4 + (i % 4) * 2, 86 - i * 5), finish)
      for (const [family, hue] of PAINT_FAMILIES) {
        for (let li = 0; li < 7; li++) {
          for (let si = 0; si < 5; si++) {
            paint(type, family, hsl((hue + (si - 2) * 3 + 360) % 360, 22 + si * 15, 90 - li * 10), finish)
          }
        }
      }
    }
  }
  return out
}

/** What is kept in the workflow file when an item is picked or shortlisted. */
export function pickOf(item: LibraryItem | PickedItem): PickedItem {
  return {
    id: item.id,
    name: item.name,
    type: item.type,
    colour: item.colour,
    colour_hex: item.colour_hex,
    pattern: item.pattern,
    finish: item.finish,
    size: item.size
  }
}

export interface LibraryFilter {
  category: string
  text?: string
  type?: string
  colour?: string
  finish?: string
  size?: string
}

/** The values a customer can filter by, in the order they first appear. */
export function facets(items: LibraryItem[], category: string): { types: string[]; colours: string[]; finishes: string[]; sizes: string[] } {
  const inCategory = items.filter((i) => i.category === category)
  const uniq = (values: string[]): string[] => [...new Set(values.filter(Boolean))]
  return {
    types: uniq(inCategory.map((i) => i.type)),
    colours: uniq(inCategory.map((i) => i.colour)),
    finishes: uniq(inCategory.map((i) => i.finish)),
    sizes: uniq(inCategory.map((i) => i.size))
  }
}

export function filterLibrary(items: LibraryItem[], f: LibraryFilter): LibraryItem[] {
  const words = (f.text ?? '').toLowerCase().split(/\s+/).filter(Boolean)
  return items.filter((i) => {
    if (i.category !== f.category) return false
    if (f.type && i.type !== f.type) return false
    if (f.colour && i.colour !== f.colour) return false
    if (f.finish && i.finish !== f.finish) return false
    if (f.size && i.size !== f.size) return false
    if (words.length === 0) return true
    const hay = `${i.name} ${i.type} ${i.colour} ${i.finish} ${i.size}`.toLowerCase()
    return words.every((w) => hay.includes(w))
  })
}
