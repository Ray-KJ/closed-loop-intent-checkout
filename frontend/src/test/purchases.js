// Explicit completed purchases for existing payment/fulfilment scenarios.
// Production drafts never receive these test defaults.
import { products } from '../mocks/products'
import { requirementsFromProduct } from '../lib/authorization'
import { briefSummary, emptyCollection } from '../lib/brief'
export function readyPurchase(draft) {
  const product = products.find((item) => item.product_id === draft.referenceProductId)
  const variant = product?.variants.find((item) => item.variant_id === draft.referenceVariantId) || product?.variants[0]
  const result = { ...draft, hard: { ...draft.hard, category: draft.hard.category || 'Trousers', color: draft.hard.color || ['Dark Blue'], size: draft.hard.size || 'M', qty: draft.hard.qty ?? 1,
    max_price: draft.hard.max_price ?? (draft.unit_max_price != null ? null : variant?.price ?? 6000) }, soft: draft.soft.length || !product ? draft.soft : requirementsFromProduct({ ...product, variants: [variant] }).soft,
    collection: { ...emptyCollection(), status: 'ready', confirmed_fields: ['max_total', ...['category', 'color', 'size', 'qty', 'max_price'].map((field) => `${draft.slot_id || 'slot1'}.hard.${field}`)] } }
  result.raw_request = briefSummary(result)
  return result
}
