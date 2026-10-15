import { useId } from 'react'

export function StoreAllowlist({ sellers, value, onChange, disabled = false }) {
  const id = useId()
  const unrestricted = value === null
  const empty = !unrestricted && value.length === 0
  function toggle(sellerId, checked) {
    onChange(checked ? [...value, sellerId] : value.filter((entry) => entry !== sellerId))
  }
  return <fieldset className="store-fieldset" disabled={disabled} aria-describedby={`${id}-hint`}>
    <legend>Allowed stores</legend>
    <div className="store-scope">
      <label className="store-option"><input type="radio" name={id} checked={unrestricted} onChange={() => onChange(null)} /><span>Any store</span></label>
      <label className="store-option"><input type="radio" name={id} checked={!unrestricted} onChange={() => onChange(sellers.map((seller) => seller.seller_id))} /><span>Choose stores</span></label>
    </div>
    {!unrestricted && <div className="store-options">{sellers.map((seller) => <label key={seller.seller_id} className="store-option store-checkbox">
      <input type="checkbox" checked={value.includes(seller.seller_id)} onChange={(event) => toggle(seller.seller_id, event.target.checked)} /><span>{seller.name}</span>
    </label>)}</div>}
    <p id={`${id}-hint`} className={`small ${empty ? 'error-text' : 'muted'}`} role={empty ? 'alert' : undefined}>{empty ? 'Select at least one store, or choose Any store.' : 'Your agent can buy only from the stores you allow. Store permissions lock when you confirm the brief.'}</p>
  </fieldset>
}
