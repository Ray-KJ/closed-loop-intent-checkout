import { useState } from 'react'
import { setDemoPrice } from '../api'
import { useAction } from '../hooks/useResource'
import { Button, Card, FormField, ActionError } from './ui'
import { money } from '../lib/format'

export function DemoPriceControl({ variantId = '', onChanged }) {
  const [variant, setVariant] = useState(variantId)
  const [price, setPrice] = useState('')
  const [result, setResult] = useState(null)
  const action = useAction()
  async function change(event) {
    event.preventDefault()
    const updated = await action.run(() => setDemoPrice(variant.trim(), Math.round(Number(price) * 100)))
    if (updated) { setResult(updated); onChanged() }
  }
  return <Card className="demo-controls"><details><summary>Demo price control</summary><p className="small muted mt">For the staged demo. A price drop can start a new check for a watching authorization. The check must pass before any purchase.</p>
    <form className="stack mt" onSubmit={change}><FormField label="Variant ID" required value={variant} onChange={(event) => setVariant(event.target.value)} disabled={action.pending} />
      <FormField label="New unit price (SGD)" type="number" required min="0.01" max="10000" step="0.01" value={price} onChange={(event) => setPrice(event.target.value)} disabled={action.pending} />
      <ActionError error={action.error} /><Button type="submit" variant="outline" disabled={action.pending}>Set demo price</Button>
    </form>{result && <p role="status" className="small muted mt">Price changed from {money(result.previous_price)} to {money(result.price)}. {result.runs_started.length} of your authorization(s) started another check.</p>}</details></Card>
}
