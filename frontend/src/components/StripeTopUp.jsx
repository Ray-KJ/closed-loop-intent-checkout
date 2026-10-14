import { useEffect, useRef, useState } from 'react'
import { createTopUp } from '../api'
import { loadTestStripe } from '../lib/stripe'
import { useAction } from '../hooks/useResource'
import { Button, Card, FormField, InfoCallout, ActionError } from './ui'

export function StripeTopUp({ onRefresh }) {
  const [amount, setAmount] = useState('50')
  const [secret, setSecret] = useState(null)
  const [status, setStatus] = useState('')
  const action = useAction()
  async function start(event) {
    event.preventDefault()
    const cents = Math.round(Number(amount) * 100)
    if (!Number.isSafeInteger(cents) || cents <= 0) return action.run(() => { throw new Error('Enter a positive amount.') })
    const result = await action.run(async () => {
      await loadTestStripe()
      return createTopUp(cents)
    })
    if (result?.client_secret) { setStatus(''); setSecret(result.client_secret) }
  }
  return <Card><h2>Add funds · Stripe test mode</h2><InfoCallout>Payment details go directly to Stripe. Your balance updates after Core receives the payment webhook.</InfoCallout>
    {!secret ? <form className="actions mt" onSubmit={start}><FormField label="Amount (SGD)" type="number" min="0.01" step="0.01" required value={amount} onChange={(event) => setAmount(event.target.value)} /><Button type="submit" disabled={action.pending}>Continue to test payment</Button></form> : <PaymentForm key={secret} secret={secret} onComplete={(message) => { setStatus(message); setSecret(null); onRefresh() }} onCancel={() => setSecret(null)} />}
    <ActionError error={action.error} />{status && <p role="status" className="small muted mt">{status}</p>}
  </Card>
}
function PaymentForm({ secret, onComplete, onCancel }) {
  const container = useRef(null)
  const payment = useRef(null)
  const [ready, setReady] = useState(false)
  const [error, setError] = useState('')
  const action = useAction()
  useEffect(() => {
    let active = true, element
    loadTestStripe().then((stripe) => {
      if (!active) return
      const elements = stripe.elements({ clientSecret: secret })
      element = elements.create('payment')
      payment.current = { stripe, elements }
      element.on('ready', () => { if (active) setReady(true) })
      element.on('loaderror', (event) => { if (active) setError(event.error.message) })
      element.mount(container.current)
    }).catch((failure) => { if (active) setError(failure.message) })
    return () => { active = false; element?.destroy(); payment.current = null }
  }, [secret])
  async function submit(event) {
    event.preventDefault()
    const result = await action.run(async () => {
      const { stripe, elements } = payment.current
      const response = await stripe.confirmPayment({ elements, confirmParams: { return_url: `${window.location.origin}/wallet` }, redirect: 'if_required' })
      if (response.error) throw new Error(response.error.message)
      return response.paymentIntent
    })
    if (result) onComplete(result.status === 'succeeded' ? 'Stripe accepted the test payment. Refresh your wallet after Core processes the webhook.' : `Payment status: ${result.status}. Check your wallet after processing.`)
  }
  return <form className="stack mt" onSubmit={submit}><div ref={container} /><ActionError error={error || action.error} /><div className="actions"><Button type="submit" disabled={!ready || action.pending}>Confirm test top-up</Button><Button variant="outline" onClick={onCancel} disabled={action.pending}>Cancel</Button></div></form>
}
