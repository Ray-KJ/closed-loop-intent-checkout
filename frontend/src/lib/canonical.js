import canonicalize from 'canonicalize'

/** Enforce the contract's integer-only JSON before RFC 8785 serialization. */
function validate(value) {
  if (value === null || typeof value === 'boolean') return
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value)) throw new Error('Signed numbers must be safe integers.')
    return
  }
  if (typeof value === 'string') {
    if (!value.isWellFormed()) throw new Error('Signed strings must contain valid Unicode.')
    return
  }
  if (Array.isArray(value)) {
    for (const item of value) validate(item)
    return
  }
  if (value && Object.getPrototypeOf(value) === Object.prototype) {
    for (const [key, item] of Object.entries(value)) { validate(key); validate(item) }
    return
  }
  throw new Error('Unsupported value in signed payload.')
}
export function canonicalJSON(value) {
  validate(value)
  return canonicalize(value)
}
export async function canonicalHash(value) {
  const bytes = new TextEncoder().encode(canonicalJSON(value))
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return `sha256:${[...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, '0')).join('')}`
}
export const signedMandate = (mandate) => {
  const { intent_id, user_id, mode, hard, soft, seller_allowlist, expires_at } = mandate
  return { intent_id, user_id, mode, hard, soft, seller_allowlist, expires_at,
    ...(Object.hasOwn(mandate, 'unit_max_price') ? { unit_max_price: mandate.unit_max_price } : {}) }
}
