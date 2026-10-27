import { AGENT_MODE } from '../lib/status'
import { defaultExpiry, requirementsFromProduct } from '../lib/authorization'
import { emptyCollection, normalizeBrief } from '../lib/brief'
export { categories } from './products'
export function makeDraft(product) {
  const suggested = product ? requirementsFromProduct(product) : { hard: { category: null, color: null, size: null }, soft: [] }
  return normalizeBrief({ ...suggested, hard: { ...suggested.hard, max_price: null, qty: null }, soft: [],
    collection: emptyCollection(), mode: AGENT_MODE.AUTO, seller_allowlist: null, expires_at: defaultExpiry(), referenceProductId: product?.product_id ?? null, referenceVariantId: product?.variants[0]?.variant_id ?? null })
}
export const welcomeMessage = 'Describe the clothes you need, for example: navy cotton joggers, size M, under SGD 60, relaxed fit. Review the structured requirements before signing.'
