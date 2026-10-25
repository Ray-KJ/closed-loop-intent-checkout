import { FormField } from './ui'

export function BudgetFields({ draft, onChange, disabled = false }) {
  const amount = (event) => event.target.value === '' ? null : Math.round(Number(event.target.value) * 100)
  return <>
    {Object.hasOwn(draft, 'unit_max_price') && <FormField label="Per-item price cap (SGD)" type="number" min="0.01" step="0.01" disabled={disabled}
      value={draft.unit_max_price == null ? '' : draft.unit_max_price / 100}
      onChange={(event) => onChange({ ...draft, unit_max_price: amount(event) })}
      hint="Maximum price for each item. Leave blank for no per-item cap." />}
    <FormField label="Total purchase budget (SGD)" type="number" min="0.01" step="0.01" disabled={disabled}
      value={draft.hard.max_price == null ? '' : draft.hard.max_price / 100}
      onChange={(event) => onChange({ ...draft, hard: { ...draft.hard, max_price: amount(event) } })}
      hint={Object.hasOwn(draft, 'unit_max_price') ? 'Maximum for all units together. At least one price limit is required before signing.' : 'Covers the total for this single-product purchase. Leave blank for no price limit.'} />
  </>
}
