import { useId } from 'react'

export function SizeSelector({ sizes, value, confirmed, onChange }) {
  const id = useId()
  return <fieldset className="size-picker" aria-describedby={`${id}-hint`}>
    <legend>Size</legend>
    <label className="store-option"><input type="checkbox" checked={confirmed && value === null} onChange={(event) => onChange(null, event.target.checked)} /><span>Any size is fine</span></label>
    <div className="size-options" role="group" aria-label="Available sizes">{[...new Set(sizes)].map((size) => <button type="button" className={`size-option ${value === size ? 'selected' : ''}`} key={size} aria-pressed={value === size} onClick={() => onChange(size, true)}>{size}</button>)}</div>
    <p className="small muted" id={`${id}-hint`}>Choose one size, or select “Any size is fine” if you have no size preference.</p>
  </fieldset>
}
