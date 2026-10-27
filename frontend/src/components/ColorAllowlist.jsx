import { useId } from 'react'
import { colorSet } from '../lib/colors'
import { Icon } from './Icon'

// Illustrative UI swatches only. Eligibility always comes from the API's names.
const swatches = { Black: '#252933', White: '#ffffff', Grey: '#93969b', Beige: '#d8c6a6', Brown: '#866348', Blue: '#477dc3', Green: '#5d996b', Orange: '#e6904b', Pink: '#d88dad', Purple: '#9a7fbd', Red: '#ca565d', Turquoise: '#59aeb0', Yellow: '#e3c55a', 'Off White': '#f6f2e7', 'Greenish Khaki': '#8e9468', 'Greyish Beige': '#bbb3a2', 'Yellowish Brown': '#aa884d' }
function swatch(color) {
  if (color.startsWith('Other') || !color) return undefined
  if (swatches[color]) return swatches[color]
  const [tone, ...rest] = color.split(' ')
  const base = swatches[rest.join(' ')]
  return base && ['Light', 'Dark'].includes(tone) ? `color-mix(in srgb, ${base} ${tone === 'Light' ? '40%' : '65%'}, ${tone === 'Light' ? 'white' : 'black'})` : undefined
}
export function ColorAllowlist({ colors, value, onChange, disabled = false, confirmed = true }) {
  const id = useId()
  const selected = colorSet(value)
  const available = [...new Set(colors)]
  const choose = (color) => onChange(selected?.includes(color) ? selected.filter((item) => item !== color) : colorSet([...(selected || []), color]), true)
  return <fieldset className="color-picker" disabled={disabled} aria-describedby={`${id}-hint`}>
    <legend>Allowed colors</legend>
    <label className="store-option"><input type="checkbox" checked={confirmed && selected === null} onChange={(event) => onChange(event.target.checked ? null : [], event.target.checked)} /><span>Any color is fine</span></label>
    {!!selected?.length && <div className="color-chips" aria-label={confirmed ? 'Selected colors' : 'Suggested colors'}>{selected.map((color) => <button type="button" className="color-chip" key={color} aria-label={`Remove color ${color}`} onClick={() => onChange(selected.filter((item) => item !== color), true)}><span className="color-swatch" style={{ '--swatch': swatch(color) }} />{color}<Icon name="close" size={12} /></button>)}</div>}
    <div className="color-options-panel">
      <div className="color-options" role="group" aria-label="Available colors">{available.map((color) => <button key={color} type="button" className={`color-option ${selected?.includes(color) ? 'selected' : ''}`} aria-pressed={Boolean(selected?.includes(color))} onClick={() => choose(color)}><span className="color-swatch" style={{ '--swatch': swatch(color) }} /><span>{color}</span>{selected?.includes(color) && <Icon name="check" size={14} />}</button>)}</div>
      {!available.length && <p className="small muted">No catalog colors are available yet.</p>}
      <p className="small muted">Swatches are illustrative. Color names and product photos are the reference.</p>
    </div>
    <p id={`${id}-hint`} className={`small ${selected?.length === 0 ? 'error-text' : 'muted'}`} role={selected?.length === 0 ? 'alert' : undefined}>{selected?.length === 0 ? 'Choose at least one color, or explicitly allow any color.' : !confirmed ? 'Choose one or more colors above, or allow any color.' : selected === null ? 'No color restriction. You can choose specific colors instead.' : 'Any one of your selected colors can match. Check suggested colors before signing.'}</p>
  </fieldset>
}
