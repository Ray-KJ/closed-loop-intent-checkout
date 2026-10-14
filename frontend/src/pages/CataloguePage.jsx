import { useCallback, useState } from 'react'
import { getCatalogueOptions, getProducts, isCoreMode } from '../api'
import { useResource } from '../hooks/useResource'
import { Button, Card, FormField, AsyncState, EmptyState } from '../components/ui'
import { ProductVisual } from '../components/ProductVisual'
import { Icon } from '../components/Icon'
import { money } from '../lib/format'

const defaults = { q: '', category: '', color: '', size: '', maxPrice: '' }
export default function CataloguePage() {
  const [filters, setFilters] = useState(defaults)
  const loader = useCallback(async () => {
    const [catalogue, options] = await Promise.all([
      getProducts({ q: filters.q, category: filters.category, color: filters.color, size: filters.size, max_price: filters.maxPrice === '' ? null : Math.round(Number(filters.maxPrice) * 100) }), getCatalogueOptions(),
    ])
    return { ...catalogue, ...options }
  }, [filters])
  const resource = useResource(loader)
  const { data } = resource
  const update = (key, value) => setFilters((current) => ({ ...current, [key]: value }))
  return <>
    <div className="catalogue-hero"><div><p className="eyebrow">YOUR SHOPPING, DELEGATED</p><h1>Clothes that meet <span>your brief.</span></h1><p>Set the requirements. Inspect the evidence.<br />Let your agent shop within your permission.</p></div>
      <div className="hero-note"><span className="icon-tile"><Icon name="shield" size={24} /></span><h3>Your rules. Your approval.</h3><p>Every purchase is checked before wallet funds move into escrow. The seller gets paid after delivery matches.</p><Button to="/agent" variant="outline">Write a purchase brief <Icon name="arrow" size={17} /></Button></div>
    </div>
    <div className="catalogue-section-heading"><h2>The clothing catalogue</h2><span className="small muted">{isCoreMode ? 'Core catalogue · SGD' : 'Synthetic demo listings · SGD'}</span></div>
    <Card className="filter-bar clothing-filters"><FormField label="Search products" type="search" placeholder="For example, joggers…" value={filters.q} onChange={(event) => update('q', event.target.value)} />
      <FormField label="Category" as="select" value={filters.category} onChange={(event) => update('category', event.target.value)}><option value="">All categories</option>{data?.categories.map((value) => <option key={value}>{value}</option>)}</FormField>
      <FormField label="Color" as="select" value={filters.color} onChange={(event) => update('color', event.target.value)}><option value="">Any color</option>{data?.colors.map((value) => <option key={value}>{value}</option>)}</FormField>
      <FormField label="Size" as="select" value={filters.size} onChange={(event) => update('size', event.target.value)}><option value="">Any size</option>{data?.sizes.map((value) => <option key={value}>{value}</option>)}</FormField>
      <FormField label="Max price (SGD)" type="number" min="0" step="0.01" placeholder="No limit" value={filters.maxPrice} onChange={(event) => update('maxPrice', event.target.value)} />
    </Card>
    <AsyncState resource={resource}><div className="results-heading"><span>{data?.products.length} matching product(s) · Up to 20 per search</span><button className="text-button" onClick={() => setFilters(defaults)}>Reset filters</button></div>
      {data?.products.length ? <div className="product-grid">{data.products.map((product) => <Card key={product.product_id} className="product-card"><ProductVisual product={product} /><div className="product-card-body">
        <p className="eyebrow">{product.category}</p><h3>{product.prod_name}</h3><p className="small muted">Sold by {product.seller_name}</p><p className="product-description">{product.detail_desc}</p>
        <p className="product-price">From {money(Math.min(...product.variants.map((variant) => variant.price)))}</p><p className="small muted variant-options">{product.variants.map((variant) => `${variant.color} / ${variant.size}`).join(' · ')}</p>
        <Button to={`/agent?product=${product.product_id}&variant=${product.variants[0].variant_id}`} variant="outline">Use as a starting point <Icon name="arrow" size={16} /></Button>
      </div></Card>)}</div> : <Card><EmptyState title="No matching variants" action={<Button variant="outline" onClick={() => setFilters(defaults)}>Clear filters</Button>}>Try another color, size or price limit. Every filter must match the same in-stock variant.</EmptyState></Card>}
    </AsyncState>
  </>
}
