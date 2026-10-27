import { FormField } from './ui'

export function BudgetFields({ draft, onChange, onFieldChange, disabled = false }) {
  const amount = (event) => event.target.value === '' ? null : Math.round(Number(event.target.value) * 100)
  const setTotal = (value) => onFieldChange ? onFieldChange('max_total', value) : onChange({ ...draft, hard: { ...draft.hard, max_price: value } })
  return <>
    <FormField label="Total purchase budget (SGD)" type="number" min="0.01" step="0.01" disabled={disabled}
      value={draft.hard.max_price == null ? '' : draft.hard.max_price / 100}
      onChange={(event) => setTotal(amount(event))}
      placeholder="Your maximum total"
      hint="Maximum for all units together. Any price limits you gave in chat remain in your purchase summary." />
  </>
}
