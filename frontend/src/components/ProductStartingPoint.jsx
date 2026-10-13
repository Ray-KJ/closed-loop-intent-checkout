import { useCallback } from 'react'
import { useSearchParams } from 'react-router'
import { getProduct } from '../api'
import { useResource } from '../hooks/useResource'
import { money } from '../lib/format'
import { AsyncState, Card } from './ui'
import { ProductVisual } from './ProductVisual'

/** Preview the catalogue selection while the brief editor is added next. */
export function ProductStartingPoint() {
  const [params] = useSearchParams()
  const productId = params.get('product')
  const variantId = params.get('variant')
  const loader = useCallback(async () => {
    if (!productId) return null
    const product = await getProduct(productId)
    const variant = variantId ? product.variants.find((item) => item.variant_id === variantId) : product.variants[0]
    if (!variant) throw new Error('This variant is unavailable. Choose another starting point from the catalogue.')
    return { product, variant }
  }, [productId, variantId])
  const resource = useResource(loader)
  if (!productId) return null
  const { product, variant } = resource.data || {}
  return <AsyncState resource={resource}>{product && <Card className="product-starting-point">
    <ProductVisual product={product} small />
    <div><p className="eyebrow">YOUR STARTING POINT</p><h2>{product.prod_name}</h2>
      <p className="muted">Sold by {product.seller_name} · {variant.color} / {variant.size} · {money(variant.price)}</p>
      <p className="muted">A reference for your brief. Selecting it does not place an order.</p>
    </div>
  </Card>}</AsyncState>
}
