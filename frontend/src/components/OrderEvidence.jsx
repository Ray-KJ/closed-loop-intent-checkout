import { useCallback } from 'react'
import { getOrderRequirements, isCoreMode } from '../api'
import { useResource } from '../hooks/useResource'
import { dateTime } from '../lib/format'
import { Card, StatusPill, InfoCallout, Button } from './ui'
import { VerdictRows } from './VerdictRows'

export function OrderEvidence({ order }) {
  const load = useCallback(() => order.verdict ? getOrderRequirements(order.intent_id) : Promise.resolve(null), [order.intent_id, order.verdict])
  const requirements = useResource(load)
  const verdict = order.verdict
  const context = requirements.data ? { ...requirements.data, seller_details: requirements.data.seller_details || [{ seller_id: order.seller_id || order.cart?.seller_id, name: order.seller_name || order.product?.seller_name || order.cart?.seller_id }] } : null
  const checkedAt = verdict?.checked_at && Number.isFinite(new Date(verdict.checked_at).getTime()) ? dateTime(verdict.checked_at) : null
  return <Card className="verdict-card order-evidence"><div className="card-heading"><div><p className="eyebrow">PURCHASE CHECK RECORD</p><h2>Purchase evidence</h2></div>{verdict && <StatusPill status={verdict.overall} />}</div>
    <p className="small muted">The checks recorded for this purchased cart.{checkedAt && ` Checked ${checkedAt} SGT.`}</p>
    {verdict ? <>
      {requirements.loading && <p role="status" className="small muted mt">Loading original requirement labels…</p>}
      {requirements.error && <div className="mt"><InfoCallout title="Original requirement labels unavailable">The recorded results and evidence are still shown using their check references.</InfoCallout><Button className="mt" variant="outline" onClick={requirements.reload}>Retry requirement labels</Button></div>}
      <VerdictRows verdict={verdict} mandate={context} simulated={!isCoreMode} />
      {verdict.overall === 'exception' && <InfoCallout title="Unverified requirements in this purchase">These recorded results retain the requirements that could not be verified at purchase.</InfoCallout>}
    </> : <p className="small muted mt">No purchase check record is available for this order.</p>}
  </Card>
}
