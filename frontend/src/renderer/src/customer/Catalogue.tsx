import { useEffect, useMemo, useState, type ReactNode } from 'react'
import type { Language, LibraryItem, PickedItem, Project, Step, Task } from '@shared/types'
import { lt, t } from '@shared/strings'
import { facets, filterLibrary, pickOf, type LibraryFilter } from '@shared/library'
import { understand } from '@shared/voice'
import type { Viewer } from '@shared/engine/selectors'
import { useStore } from '../store'
import { port } from '../port'
import { Empty, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Swatch, seedOf } from '@ui/art'
import { VoiceBar } from '@ui/voice'

const PAGE = 48

let cached: Promise<LibraryItem[]> | null = null
/** The library is read once and kept: it is thousands of rows and never changes while the app runs. */
export function loadLibrary(): Promise<LibraryItem[]> {
  cached ??= port.getLibrary()
  return cached
}

export type CatalogueStart = Partial<Pick<LibraryFilter, 'type' | 'colour' | 'finish' | 'size' | 'text'>>

/** Understands "white marble, polished" as filters. Used by the microphone here and on the step screen. */
export function filtersFromVoice(text: string, items: LibraryItem[], category: string): CatalogueStart {
  const f = facets(items, category)
  const opt = (values: string[]): { value: string; words: string[] }[] => values.map((v) => ({ value: v, words: [v.replace(/ tiles?$| flooring$/i, ''), v.replace(/s$/i, '')] }))
  const heard = understand(text, [
    { key: 'type', kind: 'option', options: opt(f.types) },
    { key: 'colour', kind: 'option', options: opt(f.colours) },
    { key: 'finish', kind: 'option', options: opt(f.finishes) },
    { key: 'size', kind: 'option', options: opt(f.sizes) }
  ]).values
  const out: CatalogueStart = {}
  for (const key of ['type', 'colour', 'finish', 'size'] as const) if (typeof heard[key] === 'string') out[key] = heard[key] as string
  return out
}

/**
 * The big catalogue for one choice: thousands of samples with search, voice,
 * filters and a shortlist. Samples only: numbered placeholder names and no prices.
 */
export function CatalogueSheet({
  project,
  task,
  step,
  viewer,
  language,
  start,
  onClose,
  onChosen
}: {
  project: Project
  task: Task
  step: Step
  viewer: Viewer
  language: Language
  start: CatalogueStart
  onClose: () => void
  onChosen: () => void
}): ReactNode {
  const { dispatch } = useStore()
  const category = step.library ?? ''
  const [items, setItems] = useState<LibraryItem[] | null>(null)
  const [filter, setFilter] = useState<CatalogueStart>(start)
  const [tab, setTab] = useState<'all' | 'saved'>('all')
  const [shown, setShown] = useState(PAGE)
  const [open, setOpen] = useState<PickedItem | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    void loadLibrary().then((list) => live && setItems(list))
    return () => {
      live = false
    }
  }, [])

  const saved = project.shortlists[step.id] ?? []
  // types are always all shown; colours, finishes and sizes follow the chosen type
  const f = useMemo(() => {
    if (!items) return { types: [], colours: [], finishes: [], sizes: [] }
    const all = facets(items, category)
    return filter.type ? { ...facets(items.filter((i) => i.type === filter.type), category), types: all.types } : all
  }, [items, category, filter.type])
  const found = useMemo(() => (items ? filterLibrary(items, { category, ...filter }) : []), [items, category, filter])
  const total = useMemo(() => (items ? items.filter((i) => i.category === category).length : 0), [items, category])
  const list: PickedItem[] = tab === 'saved' ? saved : found.slice(0, shown)
  const set = (patch: CatalogueStart): void => {
    // a new type starts fresh: its colours, finishes and sizes are different
    setFilter((prev) => ('type' in patch && patch.type !== prev.type ? { text: prev.text, ...patch } : { ...prev, ...patch }))
    setShown(PAGE)
    setTab('all')
  }
  const active = Object.values(filter).filter(Boolean).length
  const isSaved = (id: string): boolean => saved.some((s) => s.id === id)

  const toggleSave = (item: PickedItem): void => void dispatch({ type: 'shortlist.toggle', project_id: project.id, step_id: step.id, item: pickOf(item), by: viewer.id })

  async function choose(item: PickedItem): Promise<void> {
    setBusy(true)
    const result = await dispatch({ type: 'todo.complete', project_id: project.id, task_id: task.id, item: pickOf(item), by: viewer.id }, t('customer.catalogue.chosen', { name: item.name }))
    setBusy(false)
    if (result.ok) onChosen()
  }

  return (
    <>
    <Sheet title={lt(step.title)} onClose={() => (open ? setOpen(null) : onClose())} className="tall">
      <div className="banner info">
        <Icon name="info" />
        <span>{t('customer.catalogue.sample_note', { n: total.toLocaleString('en-IN') })}</span>
      </div>

      <VoiceBar language={language} hint={t(`customer.catalogue.voice_hint.${category}`)} onResult={(text) => items && set({ text: '', ...filtersFromVoice(text, items, category) })} />

      <div className="search">
        <Icon name="search" size={20} />
        <input className="input" value={filter.text ?? ''} placeholder={t('customer.catalogue.search')} onChange={(e) => set({ text: e.target.value })} aria-label={t('customer.catalogue.search')} />
      </div>

      <FilterRow label={t('customer.catalogue.type')} values={f.types} value={filter.type} onPick={(v) => set({ type: v })} />
      <FilterRow label={t('customer.catalogue.colour')} values={f.colours} value={filter.colour} onPick={(v) => set({ colour: v })} />
      <FilterRow label={t('customer.catalogue.finish')} values={f.finishes} value={filter.finish} onPick={(v) => set({ finish: v })} />
      {f.sizes.length > 0 && <FilterRow label={t('customer.catalogue.size')} values={f.sizes} value={filter.size} onPick={(v) => set({ size: v })} />}

      <div className="row" style={{ gap: 8 }}>
        <div className="seg grow" role="tablist">
          <button role="tab" aria-selected={tab === 'all'} onClick={() => setTab('all')}>
            {t('customer.catalogue.found', { n: found.length.toLocaleString('en-IN') })}
          </button>
          <button role="tab" aria-selected={tab === 'saved'} onClick={() => setTab('saved')}>
            <Icon name="heart" size={16} />
            {t('customer.catalogue.saved', { n: saved.length })}
          </button>
        </div>
        {active > 0 && (
          <button className="btn quiet sm" onClick={() => { setFilter({}); setShown(PAGE) }}>
            {t('customer.catalogue.clear')}
          </button>
        )}
      </div>

      {items === null ? (
        <p className="small">{t('customer.catalogue.loading')}</p>
      ) : list.length === 0 ? (
        <div className="card">
          <Empty icon={tab === 'saved' ? 'heart' : 'search'} title={t(tab === 'saved' ? 'customer.catalogue.saved_empty' : 'customer.catalogue.empty')} hint={t(tab === 'saved' ? 'customer.catalogue.saved_empty_hint' : 'customer.catalogue.empty_hint')} />
        </div>
      ) : (
        <div className="samples">
          {list.map((item) => (
            <div key={item.id} className="sample">
              <button className="sample-open" onClick={() => setOpen(item)} aria-label={item.name}>
                <Swatch pattern={item.pattern} colour_hex={item.colour_hex} seed={seedOf(item.id)} fill />
                <span className="sample-name">{item.name}</span>
                <span className="small">{[item.colour, item.finish, item.size].filter(Boolean).join(', ')}</span>
              </button>
              <button className="sample-heart" aria-pressed={isSaved(item.id)} aria-label={t(isSaved(item.id) ? 'customer.catalogue.unsave' : 'customer.catalogue.save')} onClick={() => toggleSave(item)}>
                <Icon name="heart" size={20} />
              </button>
            </div>
          ))}
        </div>
      )}
      {tab === 'all' && found.length > shown && (
        <button className="btn outline block" onClick={() => setShown(shown + PAGE)}>
          {t('customer.catalogue.more', { n: Math.min(PAGE, found.length - shown) })}
        </button>
      )}

    </Sheet>
      {open && (
        <Sheet title={open.name} onClose={() => setOpen(null)}>
          <div className="sample-big">
            <Swatch pattern={open.pattern} colour_hex={open.colour_hex} seed={seedOf(open.id)} fill />
          </div>
          <dl className="facts">
            <dt>{t('customer.catalogue.type')}</dt>
            <dd>{open.type}</dd>
            <dt>{t('customer.catalogue.colour')}</dt>
            <dd>{open.colour}</dd>
            <dt>{t('customer.catalogue.finish')}</dt>
            <dd>{open.finish}</dd>
            {open.size && (
              <>
                <dt>{t('customer.catalogue.size')}</dt>
                <dd>{open.size}</dd>
              </>
            )}
            <dt>{t('customer.vendors.price')}</dt>
            <dd>{t('customer.catalogue.no_price')}</dd>
          </dl>
          <div className="sheet-actions">
            <button className="btn outline" onClick={() => toggleSave(open)}>
              <Icon name="heart" size={20} />
              {t(isSaved(open.id) ? 'customer.catalogue.unsave' : 'customer.catalogue.save')}
            </button>
            <button className="btn primary" disabled={busy} onClick={() => void choose(open)}>
              <Icon name="check" size={20} />
              {t('customer.catalogue.choose')}
            </button>
          </div>
        </Sheet>
      )}
    </>
  )
}

function FilterRow({ label, values, value, onPick }: { label: string; values: string[]; value: string | undefined; onPick: (v: string | undefined) => void }): ReactNode {
  if (values.length < 2) return null
  return (
    <div className="stack tight" style={{ gap: 4 }}>
      <span className="small strong">{label}</span>
      <div className="picks scroll">
        {values.map((v) => (
          <button key={v} type="button" className="pick" aria-pressed={value === v} onClick={() => onPick(value === v ? undefined : v)}>
            {v}
          </button>
        ))}
      </div>
    </div>
  )
}
