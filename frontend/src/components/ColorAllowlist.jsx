import { useId } from 'react'
import { colorSet } from '../lib/colors'

export function ColorAllowlist({ colors, value, onChange, disabled = false }) {
  const id = useId()
  const selected = colorSet(value)
  return <fieldset className="store-fieldset" disabled={disabled} aria-describedby={`${id}-hint`}>
    <legend>Allowed colors</legend>
    <div className="store-scope">
      <label className="store-option"><input type="radio" name={id} checked={selected === null} onChange={() => onChange(null)} /><span>Any color</span></label>
      <label className="store-option"><input type="radio" name={id} checked={selected !== null} onChange={() => onChange(colors.slice(0, 1))} /><span>Choose colors</span></label>
    </div>
    {selected !== null && <div className="store-options">{colors.map((color) => <label key={color} className="store-option store-checkbox">
      <input type="checkbox" checked={selected.includes(color)} onChange={(event) => onChange(event.target.checked ? colorSet([...selected, color]) : selected.filter((item) => item !== color))} /><span>{color}</span>
    </label>)}</div>}
    <p id={`${id}-hint`} className={`small ${selected?.length === 0 ? 'error-text' : 'muted'}`} role={selected?.length === 0 ? 'alert' : undefined}>{selected?.length === 0 ? 'Choose at least one color, or allow any color.' : 'Any one of the selected colors can match your purchase.'}</p>
  </fieldset>
}
