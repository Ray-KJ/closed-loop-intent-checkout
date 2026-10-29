import { useCallback, useState } from 'react'
import { useParams } from 'react-router'
import { getOrder, revokeAuthorization, markShipped, markDelivered } from '../api'
import { useResource, useAction } from '../hooks/useResource'
import { Button, Card, PageIntro, AsyncState, StatusPill, StatusStepper, InfoCallout, KeyValueGrid, ActionError, Modal } from '../components/ui'
import { ProductVisual } from '../components/ProductVisual'
import { Icon } from '../components/Icon'
import { OrderEvidence } from '../components/OrderEvidence'
import { dateTime, money } from '../lib/format'
import { modeLabel } from '../lib/status'

export default function OrderDetailPage() {
  const { orderId } = useParams()
  const loader = useCallback(() => getOrder(orderId), [orderId])
  const resource = useResource(loader)
  const action = useAction()
  const [cancelModal, setCancelModal] = useState(false)
  const order = resource.data
  async function perform(operation) {
    const result = await action.run(operation)
    if (result) { setCancelModal(false); resource.reload() }
  }
  return <><Button to="/orders" variant="outline" className="back-link">← All orders</Button>
    <PageIntro eyebrow="ORDER DETAILS" title={order?.product?.prod_name || 'Your order'} action={order && <StatusPill status={order.status} />}><span className="mono">{orderId}</span>{order && ` · Placed ${dateTime(order.created_at)} SGT`}</PageIntro>
    <AsyncState resource={resource}>{order && <><Card className="progress-card"><StatusStepper order={order} /></Card><div className="order-detail-layout"><div className="stack">
      {order.escrow === 'HELD' && <InfoCallout title={order.shipped_at ? 'Your order is on its way.' : 'Funds are safely in escrow.'}>The seller receives funds only after delivery matches the approved purchase. Before shipment, you can revoke and receive a wallet refund.</InfoCallout>}
      {order.escrow === 'RELEASED' && <InfoCallout tone="success" title="Delivery checked. Seller paid.">{money(order.amount)} was released from escrow. {order.status === 'COMPLETED_WITH_EXCEPTIONS' && 'This purchase included requirements you explicitly accepted at cart approval.'}</InfoCallout>}
      {order.escrow === 'REFUNDED' && <InfoCallout tone="neutral" title="Funds returned to your wallet.">{money(order.amount)} was refunded. {order.status === 'FAILED' ? 'The demo delivery mismatch dispute was resolved.' : 'The authorization was revoked before shipment.'}</InfoCallout>}
      <ActionError error={action.error} /><Card><h2>Purchased item</h2><div className="detail-item"><ProductVisual product={order.product} variant={order.variant} small /><div><p className="eyebrow">{order.product.category}</p><h3>{order.product.prod_name}</h3><p className="small muted">{order.variant.color} · {order.variant.size}</p><p className="small muted">Quantity {order.cart.items[0].qty} · {money(order.cart.items[0].unit_price)} each</p></div></div><div className="order-total-line"><span>Order total</span><strong>{money(order.amount)}</strong></div></Card>
      <OrderEvidence order={order} />
      <Card><h2>Purchase and delivery history</h2><ol className="timeline mt">{(order.log || []).map((event, index) => <li key={`${event.at}-${index}`}><span className="timeline-dot" /><div><strong>{event.from === event.to ? event.actor : `${event.from || 'Created'} → ${event.to}`}</strong><p>{event.reason}</p><time dateTime={event.at}>{dateTime(event.at)} SGT</time></div></li>)}</ol></Card>
    </div><aside className="stack"><Card><div className="card-heading"><h2>Escrow details</h2><Icon name="card" /></div><KeyValueGrid entries={[
      ['Amount', money(order.amount)], ['Funds', <StatusPill key="escrow" status={order.escrow} />], ['Funding', 'In-app wallet'], ['Store', order.product.seller_name || order.cart.seller_id], ['Agent mode', modeLabel(order.mode)],
    ]} /><Button className="mt" variant="outline" to={`/authorizations?id=${order.intent_id}`}>View authorization <Icon name="arrow" size={16} /></Button><Button className="mt" variant="outline" to="/wallet">View wallet</Button>
      {order.escrow === 'HELD' && !order.shipped_at && <Button className="mt" variant="danger-text" onClick={() => setCancelModal(true)}>Revoke and refund</Button>}
    </Card><Card className="demo-controls"><p className="eyebrow">DEMO ONLY</p><h3>Fulfilment simulator</h3><p className="small muted">Mark shipment, then simulate a delivery check. A mismatch resolves a demo dispute with a refund. No acceptance countdown is used.</p><div className="stack">
      <Button variant="outline" disabled={Boolean(order.shipped_at) || order.escrow !== 'HELD' || action.pending || resource.loading} onClick={() => perform(() => markShipped(orderId))}>Mark shipped</Button>
      <Button variant="outline" disabled={!order.shipped_at || order.escrow !== 'HELD' || action.pending || resource.loading} onClick={() => perform(() => markDelivered(orderId, { matches: true }))}>Delivery matches · Release</Button>
      <Button variant="danger-text" disabled={!order.shipped_at || order.escrow !== 'HELD' || action.pending || resource.loading} onClick={() => perform(() => markDelivered(orderId, { matches: false }))}>Delivery mismatch · Refund</Button>
    </div></Card></aside></div></>}</AsyncState>
    {cancelModal && <Modal title="Revoke this unshipped purchase?" onClose={() => setCancelModal(false)}><p className="muted">The entire escrow amount returns to your wallet and the authorization becomes revoked.</p><ActionError error={action.error} /><div className="actions mt"><Button variant="danger-text" onClick={() => perform(() => revokeAuthorization(order.intent_id))} disabled={action.pending}>Revoke and refund</Button><Button variant="outline" onClick={() => setCancelModal(false)} disabled={action.pending}>Keep order</Button></div></Modal>}
  </>
}
