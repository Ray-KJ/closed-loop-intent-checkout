import { AGENT_MODE } from '../lib/status'
import { defaultExpiry, requirementsFromProduct } from '../lib/authorization'
export { categories } from './products'
export function makeDraft(product) {
  return { ...(product ? requirementsFromProduct(product) : { raw_request: '', hard: { category: null, color: null, size: null, max_price: 6000, qty: 1 }, soft: [] }),
    mode: AGENT_MODE.AUTO, seller_allowlist: null, expires_at: defaultExpiry(), referenceProductId: product?.product_id ?? null, referenceVariantId: product?.variants[0]?.variant_id ?? null }
}
export const welcomeMessage = 'Describe the clothes you need, for example: navy cotton joggers, size M, under SGD 60, relaxed fit. Review the structured requirements before signing.'
