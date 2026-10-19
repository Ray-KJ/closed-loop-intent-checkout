import { useRef, useState } from 'react'
import { addDemoFunds, getWallet, isCoreMode } from '../api'
import { StripeTopUp } from '../components/StripeTopUp'
import { useResource, useAction } from '../hooks/useResource'
import { useUser } from '../state/useUser'
import { Button, Card, FormField, PageIntro, AsyncState, EmptyState, InfoCallout, KeyValueGrid, ActionError } from '../components/ui'
import { money, dateTime } from '../lib/format'

export default function WalletPage() {
  const { user, loading } = useUser()
  return <><PageIntro eyebrow="YOUR MONEY, ACCOUNTED FOR" title="Your wallet">Available funds, held purchases and a record of every movement.</PageIntro>
    {loading ? <p role="status">Loading account…</p> : user ? <Wallet key={user.user_id} /> : <Card><EmptyState title="Sign in to see your wallet" action={<Button to="/login">Sign in</Button>}>Each demo account has its own seeded balance and transaction history.</EmptyState></Card>}
  </>
}
function Wallet() {
  const resource = useResource(getWallet)
  const action = useAction()
  const [amount, setAmount] = useState('50')
  const requestKey = useRef(null)
  async function topUp(event) {
    event.preventDefault()
    const cents = Math.round(Number(amount) * 100)
    if (!requestKey.current || requestKey.current.amount !== cents) requestKey.current = { amount: cents, key: crypto.randomUUID() }
    const result = await action.run(() => addDemoFunds(cents, requestKey.current.key))
    if (result) { requestKey.current = null; resource.reload() }
  }
  return <AsyncState resource={resource}>{resource.data && <div className="stack">
    <Card><div className="card-heading"><h2>Balance</h2><Button variant="outline" onClick={resource.reload}>Refresh</Button></div><KeyValueGrid entries={[
      ['Available to spend', money(resource.data.balance)], ['Held in escrow', money(resource.data.escrow_held)],
    ]} /><p className="small muted mt">Checkout moves money into escrow. Delivery releases it to the seller; a mismatch or unshipped cancellation refunds it.</p></Card>
    <Card><h2>Add demo funds</h2><InfoCallout title="Seeded demo balance">{isCoreMode ? 'Core credits your demo wallet through its ledger. This does not charge a card.' : 'Local demo users start with SGD 200. These funds are simulated.'} Add up to SGD 1,000 per request.</InfoCallout><form className="actions mt" onSubmit={topUp}><FormField label="Amount (SGD)" type="number" min="0.01" max="1000" step="0.01" required disabled={action.pending} value={amount} onChange={(event) => setAmount(event.target.value)} /><Button type="submit" disabled={action.pending}>Add demo funds</Button></form><div className="mt"><ActionError error={action.error} /></div></Card>
    {isCoreMode && <StripeTopUp onRefresh={resource.reload} />}
    <Card><h2>Wallet history</h2><div className="ledger-list mt">{resource.data.entries.map((entry) => <div key={entry.entry_id} className="ledger-row"><div><strong>{{ credit: 'Stripe top-up', seed: 'Demo funds added', hold: 'Purchase held in escrow', release: 'Escrow released', refund: 'Purchase refunded' }[entry.kind] || 'Wallet movement'}</strong><span className="small muted">{dateTime(entry.at)} SGT</span><span className="mono small muted">{entry.ref}</span>{entry.order_id && <Button to={`/orders/${entry.order_id}`} variant="outline">View order</Button>}</div><strong className={entry.amount > 0 ? 'credit-amount' : ''}>{entry.amount > 0 ? '+' : '−'}{money(Math.abs(entry.amount))}</strong></div>)}</div></Card>
  </div>}</AsyncState>
}
