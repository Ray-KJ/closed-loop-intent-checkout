import { isCoreMode } from '../api'
import { useCallback, useState } from 'react'
import { getProduct } from '../api'
import { useResource } from '../hooks/useResource'
import { ProductVisual } from './ProductVisual'
import { Card, FilterTabs, InfoCallout, StatusPill, KeyValueGrid } from './ui'
import { money } from '../lib/format'
import { sellerName } from '../lib/sellers'
import { VerdictRows } from './VerdictRows'
import { hasRetainedCart, runInProgress } from '../lib/purchase'

export function CartReview({ mandate }) {
  const [view, setView] = useState('itemized')
  const cart = mandate.latest_cart
  const verdict = mandate.verdict
  const productId = cart?.items[0].product_id
  const loadProduct = useCallback(() => mandate.product_snapshot ? Promise.resolve(mandate.product_snapshot) : productId ? getProduct(productId) : Promise.resolve(null), [productId, mandate.product_snapshot])
  const product = useResource(loadProduct)
  const selectedVariant = product.data?.variants.find((variant) => variant.variant_id === cart?.items[0].variant_id)
  if (!cart || !verdict) return null
  return <Card className="verdict-card"><div className="card-heading"><div><p className="eyebrow">{mandate.order_id ? 'PURCHASE CHECK RECORD' : 'BEFORE MONEY MOVES'}</p><h2>{mandate.order_id ? 'Purchase and evidence' : 'Review the proposed purchase'}</h2></div><StatusPill status={verdict.overall} /></div>
    {hasRetainedCart(mandate) && <InfoCallout tone="warning" title="Cart from an earlier run">The latest search found no new purchase. This is the previous checked cart, not a result from the latest run. Review it before approving; Core checks its price and stock again before payment.</InfoCallout>}
    {!mandate.order_id && mandate.mode === 'confirm' && runInProgress(mandate) && <InfoCallout title="Agent run in progress">Cart approval is unavailable until the agent finishes. No approval can be submitted while it is running.</InfoCallout>}
    {product.data && <div className="detail-item"><ProductVisual product={product.data} variant={selectedVariant} small /><div><h3>{product.data.prod_name}</h3><p className="small muted">{selectedVariant?.color} · {selectedVariant?.size}</p><p className="small muted">{product.data.detail_desc}</p></div></div>}
    {product.error && <InfoCallout tone="danger">{product.error}</InfoCallout>}
    <KeyValueGrid entries={[
      ['Variant', cart.items[0].variant_id], ['Store', sellerName(cart.seller_id, mandate.seller_details)], ['Quantity', cart.items[0].qty],
      ['Unit price', money(cart.items[0].unit_price)], ['Total', money(cart.total)],
    ]} />
    <div className="mt"><FilterTabs label="Review detail" options={[{ value: 'itemized', label: 'Every requirement' }, { value: 'summary', label: 'Summary' }]} value={view} onChange={setView} /></div>
    {view === 'itemized' ? <VerdictRows verdict={verdict} mandate={mandate} simulated={!isCoreMode} /> : <InfoCallout tone={verdict.overall === 'pass' ? 'success' : verdict.overall === 'fail' ? 'danger' : 'warning'} title="Purchase summary">
      {cart.items[0].qty} item(s) for {money(cart.total)}. {verdict.constraints.filter((check) => check.result === 'fail').length} failed and {verdict.constraints.filter((check) => check.result === 'exception').length} unverified requirement(s). Switch to every requirement to inspect the evidence.
    </InfoCallout>}
    {verdict.overall !== 'pass' && <InfoCallout tone="warning" title="Read the evidence before deciding">{mandate.order_id ? 'The evidence accepted with this purchase is retained here.' : verdict.overall === 'fail' ? 'A requirement does not match. This cart cannot be approved or purchased. Run the agent again or wait for a matching purchase.' : 'Some requirements cannot be determined from the listing. Automatic buying is blocked. In confirmation mode, you may approve after reviewing these unknowns.'}</InfoCallout>}
  </Card>
}
