import { useState, type ReactNode } from 'react'
import type { CatalogueItem, Partner } from '@shared/types'
import { keysOf, label, t } from '@shared/strings'
import { useStore } from '../store'
import { Empty, Field, PickOne, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'

/** Vendor: items, units and lead time. No prices are entered or invented here. */
export function Catalogue({ partner }: { partner: Partner }): ReactNode {
  const { data, dispatch } = useStore()
  const [editing, setEditing] = useState<CatalogueItem | 'new' | null>(null)
  if (!data) return null
  const items = data.catalogue.filter((c) => c.vendor_id === partner.id)

  return (
    <div className="page">
      <header className="head">
        <div className="stack tight grow">
          <h1 className="display">{t('partner.catalogue.title')}</h1>
          <span className="small">{label('category', partner.category)}</span>
        </div>
        <button className="btn primary" onClick={() => setEditing('new')}>
          <Icon name="plus" size={20} />
          {t('partner.catalogue.add')}
        </button>
      </header>
      <div className="banner info"><Icon name="payment" /><div>{t('partner.catalogue.price_note')}</div></div>

      {items.length === 0 ? (
        <div className="card"><Empty icon="store" title={t('partner.catalogue.empty')} hint={t('partner.catalogue.empty_hint')} /></div>
      ) : (
        <div className="list">
          {items.map((item) => (
            <button key={item.id} className="item" onClick={() => setEditing(item)}>
              <span className="grow stack tight" style={{ gap: 2 }}>
                <span className="item-title">{item.name}</span>
                <span className="small">
                  {item.unit}, {item.lead_time_days === null ? t('partner.catalogue.lead_none') : t('partner.catalogue.lead_value', { n: item.lead_time_days })}
                </span>
              </span>
              <span className="chip demo">{t('common.not_set')} ({item.price_label})</span>
              <Icon name="edit" size={20} />
            </button>
          ))}
        </div>
      )}

      {editing && (
        <ItemSheet
          partner={partner}
          item={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onRemove={(id) => {
            void dispatch({ type: 'catalogue.remove', vendor_id: partner.id, item_id: id }, t('partner.catalogue.removed'))
            setEditing(null)
          }}
        />
      )}
    </div>
  )
}

function ItemSheet({ partner, item, onClose, onRemove }: { partner: Partner; item: CatalogueItem | null; onClose: () => void; onRemove: (id: string) => void }): ReactNode {
  const { dispatch } = useStore()
  const [name, setName] = useState(item?.name ?? '')
  const [unit, setUnit] = useState(item?.unit ?? '')
  const [lead, setLead] = useState(item?.lead_time_days === null || item === null ? '' : String(item.lead_time_days))
  const [category, setCategory] = useState(item?.category ?? partner.category)
  const categories = [...new Set([...keysOf('category'), category])]

  async function save(): Promise<void> {
    const result = await dispatch(
      { type: 'catalogue.save', vendor_id: partner.id, item: { id: item?.id, name, unit, category, lead_time_days: lead.trim() === '' ? null : Number(lead) } },
      t('partner.catalogue.saved')
    )
    if (result.ok) onClose()
  }

  return (
    <Sheet title={item ? t('partner.catalogue.edit') : t('partner.catalogue.add')} onClose={onClose}>
      <Field label={t('partner.catalogue.name')}>
        <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
      </Field>
      <Field label={t('partner.catalogue.unit')}>
        <input className="input" value={unit} placeholder={t('partner.catalogue.unit_ph')} onChange={(e) => setUnit(e.target.value)} />
      </Field>
      <Field label={t('partner.catalogue.lead')} hint={t('partner.profile.optional')}>
        <input className="input" value={lead} inputMode="numeric" onChange={(e) => setLead(e.target.value)} />
      </Field>
      <Field label={t('partner.catalogue.category')}>
        <PickOne options={categories} value={category} onChange={setCategory} labelOf={(c) => label('category', c)} />
      </Field>
      <div className="sheet-actions">
        {item && <button className="btn outline" onClick={() => onRemove(item.id)}>{t('partner.catalogue.remove')}</button>}
        <button className="btn primary" onClick={() => void save()}>{t('partner.catalogue.save')}</button>
      </div>
    </Sheet>
  )
}
