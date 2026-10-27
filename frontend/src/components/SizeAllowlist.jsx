import { useId } from 'react'

export function SizeAllowlist({ sizes, value, confirmed, onChange }) {
  const id = useId()
  const selected = value || []
  return <fieldset className="size-picker" aria-describedby={`${id}-hint`}>
    <legend>Accepted sizes</legend>
    <label className="store-option"><input type="checkbox" checked={confirmed && value === null} onChange={(event) => onChange(event.target.checked ? null : [])} /><span>Any size is fine</span></label>
    <div className="size-options" role="group" aria-label="Available sizes">{[...new Set(sizes)].map((size) => <button type="button" className={`size-option ${selected.includes(size) ? 'selected' : ''}`} key={size} aria-pressed={selected.includes(size)} onClick={() => onChange(selected.includes(size) ? selected.filter((item) => item !== size) : [...selected, size])}>{size}</button>)}</div>
    <p className="small muted" id={`${id}-hint`}>Choose the sizes you would accept. Your purchase uses one size, not one of each.</p>
    {selected.length > 1 && <p className="small muted" role="status">Any one of the selected sizes is acceptable. You can continue chatting and save this brief. Purchasing with multiple accepted sizes is still a preview; signing is not available yet.</p>}
  </fieldset>
}
