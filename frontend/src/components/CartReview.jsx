import { isCoreMode } from '../api'
import { colorLabel } from '../lib/colors'
import { useCallback, useState } from 'react'
import { getProduct } from '../api'
import { useResource } from '../hooks/useResource'
import { ProductVisual } from './ProductVisual'
import { Card, FilterTabs, InfoCallout, StatusPill, KeyValueGrid } from './ui'
import { money, dateTime } from '../lib/format'
import { allowedStoreNames, sellerName } from '../lib/sellers'

export function CartReview({ mandate }) {
  const [view, setView] = useState('itemized')
  const cart = mandate.latest_cart
  const verdict = mandate.verdict
  const productId = cart?.items[0].product_id
  const loadProduct = useCallback(() => mandate.product_snapshot ? Promise.resolve(mandate.product_snapshot) : productId ? getProduct(productId) : Promise.resolve(null), [productId, mandate.product_snapshot])
  const product = useResource(loadProduct)
  const selectedVariant = product.data?.variants.find((variant) => variant.variant_id === cart?.items[0].variant_id)
  if (!cart || !verdict) return null
  const requirement = (check) => {
    if (check.constraint === 'seller_allowlist') return `Allowed stores: ${allowedStoreNames(mandate.seller_allowlist, mandate.seller_details)}`
    if (check.constraint.startsWith('soft.')) return mandate.soft.find((item) => item.id === check.constraint.slice(5))?.text
    const field = check.constraint.slice(5)
    const value = mandate.hard[field]
    if (field === 'color') return `Color: ${colorLabel(value)}`
    const label = { category: 'Category', color: 'Color', size: 'Size', qty: 'Quantity' }[field]
    return field === 'max_price' ? value === null ? 'No budget limit' : `Total ≤ ${money(value)}` : `${label}: ${value === null ? 'Any' : value}`
  }
  return <Card className="verdict-card"><div className="card-heading"><div><p className="eyebrow">{mandate.order_id ? 'PURCHASE CHECK RECORD' : 'BEFORE MONEY MOVES'}</p><h2>{mandate.order_id ? 'Purchase and evidence' : 'Review the proposed purchase'}</h2></div><StatusPill status={verdict.overall} /></div>
    {product.data && <div className="detail-item"><ProductVisual product={product.data} variant={selectedVariant} small /><div><h3>{product.data.prod_name}</h3><p className="small muted">{selectedVariant?.color} · {selectedVariant?.size}</p><p className="small muted">{product.data.detail_desc}</p></div></div>}
    {product.error && <InfoCallout tone="danger">{product.error}</InfoCallout>}
    <KeyValueGrid entries={[
      ['Variant', cart.items[0].variant_id], ['Store', sellerName(cart.seller_id, mandate.seller_details)], ['Quantity', cart.items[0].qty],
      ['Unit price', money(cart.items[0].unit_price)], ['Total', money(cart.total)],
    ]} />
    <div className="mt"><FilterTabs label="Review detail" options={[{ value: 'itemized', label: 'Every requirement' }, { value: 'summary', label: 'Summary' }]} value={view} onChange={setView} /></div>
    {view === 'itemized' ? <div className="verdict-list mt">{verdict.constraints.map((check) => <div key={check.constraint} className="verdict-row">
      <div><strong>{requirement(check)}</strong><span className="small muted">{check.constraint.startsWith('soft.') ? isCoreMode ? 'Text requirement · LLM judge' : 'Text requirement · Simulated judge' : 'Structured requirement · Rule check'}</span></div>
      <StatusPill status={check.result} />
      <p className="small">{check.actor === 'llm_judge' ? check.evidence.quote ? <>Evidence: “{check.evidence.quote}” <span className="muted">from {check.evidence.source_field}</span></> : 'The description does not establish this requirement.' : <>Actual: {check.constraint === 'hard.max_price' ? money(check.evidence.value) : check.constraint === 'hard.qty' ? `${check.evidence.value} available in stock` : check.constraint === 'seller_allowlist' ? sellerName(check.evidence.value, mandate.seller_details) : String(check.evidence.value)}</>}</p>
    </div>)}</div> : <InfoCallout tone={verdict.overall === 'pass' ? 'success' : verdict.overall === 'fail' ? 'danger' : 'warning'} title="Purchase summary">
      {cart.items[0].qty} item(s) for {money(cart.total)}. {verdict.constraints.filter((check) => check.result === 'fail').length} failed and {verdict.constraints.filter((check) => check.result === 'exception').length} unverified requirement(s). Switch to every requirement to inspect the evidence.
    </InfoCallout>}
    {verdict.overall !== 'pass' && <InfoCallout tone="warning" title="Read the evidence before deciding">{mandate.order_id ? 'You explicitly approved this flagged cart. These results are retained with the purchase record.' : 'Some requirements do not match or cannot be verified. Automatic buying is blocked. In confirmation mode, you can explicitly approve this cart after reviewing the exceptions.'}</InfoCallout>}
  </Card>
}
export function AgentProgress({ mandate }) {
  if (!mandate.run_events?.length) return null
  return <Card><h2>Your agent’s steps</h2><p className="small muted">{isCoreMode ? 'Actions and results recorded by Core.' : 'Demo search and pick sequence · No live AI connection.'}</p>
    <ol className="timeline mt">{mandate.run_events.map((event) => <li key={event.step}><span className="timeline-dot" /><div><strong>Step {event.step} · {event.proposal.kind === 'search' ? 'Search catalogue' : 'Pick a variant'}</strong>
      <p>{event.proposal.rationale}</p><p className="small muted">{event.proposal.kind === 'search' ? `${event.results?.length ?? 0} product(s) returned` : `${(event.proposal.variant_id || event.proposal.items?.[0]?.variant_id)} · Quantity ${(event.proposal.qty || event.proposal.items?.[0]?.qty)}`}</p><time>{dateTime(event.at)} SGT</time></div></li>)}</ol>
  </Card>
}
