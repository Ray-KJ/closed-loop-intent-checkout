import { useCallback, useState } from 'react'
import { getProducts, setDemoPrice } from '../api'
import { useAction, useResource } from '../hooks/useResource'
import { Button, Card, FormField, ActionError, AsyncState } from './ui'
import { money } from '../lib/format'

export function DemoPriceControl({ onChanged }) {
  const [variant, setVariant] = useState('')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const load = useCallback(() => getProducts(search ? { q: search } : {}), [search])
  const catalogue = useResource(load)
  const [price, setPrice] = useState('')
  const [result, setResult] = useState(null)
  const action = useAction()
  async function change(event) {
    event.preventDefault()
    if (!catalogue.data?.products.some((product) => product.variants.some((item) => item.variant_id === variant))) return
    const updated = await action.run(() => setDemoPrice(variant.trim(), Math.round(Number(price) * 100)))
    if (updated) { setResult(updated); catalogue.reload(); onChanged() }
  }
  return <Card className="demo-controls"><details><summary>Demo price control</summary><p className="small muted mt">For the staged demo. A price drop can start a new check for a watching authorization. The check must pass before any purchase.</p>
    <form className="stack mt" onSubmit={(event) => { event.preventDefault(); setVariant(''); setResult(null); setSearch(query.trim()); catalogue.reload() }}>
      <FormField label="Find a product" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="For example, joggers" disabled={action.pending} hint="Search the catalogue if the product is not in the first 20 results." />
      <Button type="submit" variant="outline" disabled={action.pending}>Search catalogue</Button>
    </form>
    <AsyncState resource={catalogue}><form className="stack mt" onSubmit={change}>
      <FormField label="Product and variant to reprice" as="select" required value={variant} onChange={(event) => { setVariant(event.target.value); setResult(null) }} disabled={action.pending || catalogue.loading}
        hint="Price and variant ID come first. Demo copy marks the planted look-alike; choose explicitly before changing a price.">
        <option value="">Choose a product and variant</option>
        {catalogue.data?.products.flatMap((product) => product.variants.map((item) => <option key={item.variant_id} value={item.variant_id}>
          {money(item.price)} · {item.variant_id.startsWith('var_demo_') ? 'Demo copy · ' : ''}{item.variant_id} · {product.prod_name} · {item.color} · {item.size} · {product.seller_name}
        </option>))}
      </FormField>
      {catalogue.data?.products.length === 0 && <p className="small muted">No products found. Try another search.</p>}
      <FormField label="New unit price (SGD)" type="number" required min="0.01" max="10000" step="0.01" value={price} onChange={(event) => setPrice(event.target.value)} disabled={action.pending} />
      <ActionError error={action.error} /><Button type="submit" variant="outline" disabled={action.pending || catalogue.loading || !variant}>Set demo price</Button>
    </form></AsyncState>{result && <p role="status" className="small muted mt">Updated {result.variant_id}: price changed from {money(result.previous_price)} to {money(result.price)}. {result.runs_started.length} of your authorization(s) started another check.</p>}</details></Card>
}
