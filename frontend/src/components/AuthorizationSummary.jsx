import { colorLabel } from '../lib/colors'
import { KeyValueGrid, StatusPill } from './ui'
import { modeLabel } from '../lib/status'
import { expiryDate, money } from '../lib/format'
import { allowedStoreNames } from '../lib/sellers'

export function AuthorizationSummary({ authorization }) {
  const { hard, soft } = authorization
  return <>
    <p className="authorization-summary muted">{authorization.raw_request}</p>
    <KeyValueGrid entries={[
      ['Category', hard.category || 'Any clothing category'], ['Color', colorLabel(hard.color)],
      ['Size', hard.size || 'Any size'], ['Quantity', hard.qty ?? 'Any quantity'],
      ...(Object.hasOwn(authorization, 'unit_max_price') ? [['Per-item price cap', authorization.unit_max_price == null ? 'No limit' : money(authorization.unit_max_price)]] : []),
      ['Total budget', hard.max_price === null ? 'No limit' : money(hard.max_price)], ['Agent mode', modeLabel(authorization.mode)],
      ['Allowed stores', allowedStoreNames(authorization.seller_allowlist, authorization.seller_details)],
      ['Valid through', `${expiryDate(authorization.expires_at)} (SGT)`], ['Funding', 'In-app wallet → escrow'],
    ]} />
    <div className="section-divider"><h3>Requirements needing evidence</h3>
      {soft.length ? <ul className="condition-list">{soft.map((item) => <li key={item.id}><span className="mono small">{item.id}</span>{item.text}</li>)}</ul> : <p className="muted small">No additional text requirements.</p>}
    </div>
    <div className="summary-footer"><span className="small muted">Permission ends at midnight after the date shown above</span><StatusPill status={authorization.expired ? 'EXPIRED' : authorization.status} /></div>
  </>
}
