// One place for all UI text. Add ta.ts later and switch on the customer's language.
import { en } from './en'
import type { LText } from '../types'

type Vars = Record<string, string | number>

function lookup(key: string): string | undefined {
  let node: unknown = en
  for (const part of key.split('.')) {
    if (node && typeof node === 'object' && part in (node as object)) {
      node = (node as Record<string, unknown>)[part]
    } else {
      return undefined
    }
  }
  return typeof node === 'string' ? node : undefined
}

/** t('home.title') or t('engine.declined', { name: 'Selvam' }) */
export function t(key: string, vars: Vars = {}): string {
  const text = lookup(key)
  if (text === undefined) return key
  return text.replace(/\{(\w+)\}/g, (_, name: string) => (name in vars ? String(vars[name]) : `{${name}}`))
}

/** A list of options kept in the strings file, for example t-lists of styles. */
export function options(name: 'styles' | 'materials' | 'priorities' | 'districts' | 'relations'): string[] {
  return en.options[name]
}

/** Ids under one group of the strings file, for example every skill or category. */
export function keysOf(group: 'skill' | 'category'): string[] {
  return Object.keys(en[group])
}

/** Text stored in the data file (journey and step titles). */
export function lt(text: LText | undefined, lang: 'en' | 'ta' = 'en'): string {
  if (!text) return ''
  return text[lang] ?? text.en
}

/** Turns an id like "building_materials" into "Building materials" when no label exists. */
export function label(group: string, id: string): string {
  const found = lookup(`${group}.${id}`)
  if (found) return found
  const words = id.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}
