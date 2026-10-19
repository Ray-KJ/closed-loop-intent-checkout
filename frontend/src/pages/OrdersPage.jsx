import { useState } from 'react'
import { getOrders } from '../api'
import { useResource } from '../hooks/useResource'
import { Button, Card, PageIntro, AsyncState, EmptyState, FilterTabs, StatusPill } from '../components/ui'
import { ProductVisual } from '../components/ProductVisual'
import { Icon } from '../components/Icon'
import { date, money } from '../lib/format'
import { modeLabel } from '../lib/status'

const matches = { all: () => true, progress: (order) => order.escrow === 'HELD', completed: (order) => order.escrow !== 'HELD' }
export default function OrdersPage() {
  const resource = useResource(getOrders)
  const [filter, setFilter] = useState('all')
  const orders = resource.data || []
  const visible = orders.filter(matches[filter])
  return <><PageIntro eyebrow="FROM CHECKOUT TO DELIVERY" title="Your orders" action={<Button to="/authorizations" variant="outline">Review authorizations<Icon name="arrow" size={17} /></Button>}>Orders appear after checkout. Proposed carts awaiting your approval stay with their authorization.</PageIntro>
    <AsyncState resource={resource}><FilterTabs label="Order filters" options={[{ value: 'all', label: 'All' }, { value: 'progress', label: 'In progress' }, { value: 'completed', label: 'Resolved' }].map((option) => ({ ...option, count: orders.filter(matches[option.value]).length }))} value={filter} onChange={setFilter} />
      {visible.length ? <div className="orders-list">{visible.map((order) => <Card key={order.order_id} className="order-row"><div className="order-row-top"><div><span className="mono order-id">{order.order_id}</span><span className="small muted">{date(order.created_at)}</span></div><StatusPill status={order.status} /></div>
        <div className="order-row-body"><ProductVisual product={order.product} variant={order.variant} small /><div className="order-item-summary"><h3>{order.product.prod_name}</h3><p className="small muted">{order.variant.color} · {order.variant.size} · Quantity {order.cart.items[0].qty}</p><p className="small muted">{modeLabel(order.mode)} · {order.delivered_at ? 'Delivery checked' : order.escrow === 'REFUNDED' ? 'Cancelled before shipment' : order.shipped_at ? 'Shipped' : 'Awaiting shipment'}</p></div><div className="order-total"><strong>{money(order.amount)}</strong><StatusPill status={order.escrow} /></div><Button variant="outline" to={`/orders/${order.order_id}`}>View<Icon name="arrow" size={16} /></Button></div>
      </Card>)}</div> : <Card className="mt"><EmptyState title={orders.length ? 'No orders in this view' : 'No orders yet'} action={<Button to="/agent" variant="outline">Buy with agent</Button>}>Sign a brief and run the agent. A passing automatic purchase or approved confirmation cart creates an order.</EmptyState></Card>}
    </AsyncState>
  </>
}
