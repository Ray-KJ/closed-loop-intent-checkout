import { useState } from 'react'
import { isCoreMode } from '../api'
import { dateTime, money } from '../lib/format'
import { sellerName } from '../lib/sellers'
import { reasoningForDisplay, rejectionMessage } from '../lib/agentProgress'
import { Card } from './ui'

const text = (value) => typeof value === 'string' ? value : JSON.stringify(value ?? '')
const amount = (value) => Number.isSafeInteger(value) ? money(value) : 'Not recorded'
const filterLabels = { q: 'Search', category: 'Category', color: 'Color', size: 'Size', max_price: 'Unit price up to' }

export function SearchResultList({ products, sellers = [] }) {
  return <div className="agent-search-product-list">{products.map((product, index) => {
    const variants = Array.isArray(product.variants) ? product.variants : []
    return <article className="agent-search-product" key={product.product_id || index}>
      <header><div><h3>{text(product.prod_name) || 'Unnamed product'}</h3><p className="small muted">{text(product.category)} · Sold by {text(product.seller_name || sellerName(product.seller_id, sellers))}</p></div></header>
      {product.detail_desc && <p className="small agent-listing-description">{text(product.detail_desc)}</p>}
      {variants.length ? <div className="agent-variants"><table><caption className="small muted">Variants returned for this search</caption><thead><tr><th scope="col">Color</th><th scope="col">Size</th><th scope="col">Unit price</th><th scope="col">Variant</th></tr></thead><tbody>{variants.map((variant, position) => <tr key={variant.variant_id || position}><td>{text(variant.color)}</td><td>{text(variant.size)}</td><td>{amount(variant.price)}</td><td><code>{text(variant.variant_id)}</code></td></tr>)}</tbody></table></div> : <p className="small muted">No variants were returned for this product.</p>}
    </article>
  })}</div>
}

function SearchResults({ event, sellers }) {
  const [open, setOpen] = useState(false)
  const products = Array.isArray(event.results) ? event.results : []
  if (!products.length) return <p className="small muted">No products returned for this search.</p>
  const filters = event.proposal?.filters
  const shown = filters && typeof filters === 'object' ? Object.entries(filters).filter(([key, value]) => filterLabels[key] && value !== null && value !== '') : []
  return <details className="agent-search-results" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>View {products.length} search result{products.length === 1 ? '' : 's'}</summary>
    {open && <><p className="small muted">Products and prices recorded for this step.</p>
      {shown.length > 0 && <dl className="agent-search-filters">{shown.map(([key, value]) => <div key={key}><dt>{filterLabels[key]}</dt><dd>{key === 'max_price' ? amount(value) : text(value)}</dd></div>)}</dl>}
      <SearchResultList products={products} sellers={sellers} />
    </>}
  </details>
}

export function AgentProgress({ mandate }) {
  const events = Array.isArray(mandate.run_events) ? mandate.run_events : []
  if (!events.length) return null
  return <Card className="agent-progress"><h2>Your agent’s steps</h2><p className="small muted">{isCoreMode ? 'Actions and results recorded by Core.' : 'Demo search and pick sequence · No live AI connection.'}</p>
    <ol className="timeline agent-timeline">{events.map((event, index) => {
      const proposal = event.proposal && typeof event.proposal === 'object' ? event.proposal : {}
      const kind = proposal.kind
      const item = proposal.items?.[0]
      const reasons = Array.isArray(event.rejections) ? event.rejections : []
      const rejected = event.accepted === false || reasons.length > 0
      const at = event.at && Number.isFinite(new Date(event.at).getTime()) ? dateTime(event.at) : null
      return <li key={`${event.run_id || 'demo'}-${event.step ?? index}`}><span className="timeline-dot" /><div><strong>Step {event.step} · {kind === 'search' ? 'Search catalogue' : kind === 'pick' ? 'Pick a variant' : `Proposed action: ${text(kind)}`}</strong>
        <p>{reasoningForDisplay(proposal.rationale)}</p>
        {rejected ? <div className="agent-rejections"><p>Proposal not executed</p><ul aria-label="Reasons proposal was rejected">{reasons.length ? reasons.map((reason, position) => <li key={position}>{rejectionMessage(reason, proposal, mandate)}</li>) : <li>Core rejected this proposal; no reason details were provided.</li>}</ul></div> : kind === 'search' ? <SearchResults event={event} sellers={mandate.seller_details} /> : <p className="small muted">{kind === 'pick' ? `${text(proposal.variant_id || item?.variant_id)} · Quantity ${text(proposal.qty ?? item?.qty)}` : 'This action was not executed.'}</p>}
        {at && <time dateTime={event.at}>{at} SGT</time>}
      </div></li>
    })}</ol>
  </Card>
}
