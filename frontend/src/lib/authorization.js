import { colorSet } from './colors'

export const isoTime = (value = Date.now()) => new Date(value).toISOString().replace(/\.\d{3}Z$/, 'Z')
const SINGAPORE_OFFSET = 8 * 3600000
export const singaporeDate = (value = Date.now()) => new Date(new Date(value).getTime() + SINGAPORE_OFFSET).toISOString().slice(0, 10)
// Permission includes the selected Singapore date, then expires at the next midnight.
export function expiryInputValue(value) {
  const timestamp = value != null ? new Date(value).getTime() : NaN
  return Number.isFinite(timestamp) ? singaporeDate(timestamp - 1) : ''
}
export function expiryFromInput(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null
  const timestamp = Date.parse(`${value}T00:00:00+08:00`)
  if (!Number.isFinite(timestamp) || singaporeDate(timestamp) !== value) return null
  return isoTime(timestamp + 86400000)
}
export const defaultExpiry = () => expiryFromInput(singaporeDate(Date.now() + 86400000))
export function expiryDateBounds(now = Date.now()) {
  return { min: singaporeDate(now + 3600000 - 1), max: singaporeDate(now + 30 * 86400000 - 86400000) }
}
export function validateExpiry(value, now = Date.now()) {
  const timestamp = typeof value === 'string' ? Date.parse(value) : NaN
  if (!Number.isFinite(timestamp) || isoTime(timestamp) !== value || timestamp <= now) {
    throw new Error('Choose a valid expiry date that ends in the future (Singapore time).')
  }
  if (timestamp < now + 3600000) throw new Error('Choose an expiry at least 1 hour from now (expires_too_soon).')
  if (timestamp > now + 30 * 86400000) throw new Error('Choose an expiry within 30 days (expires_too_late).')
}
export function requirementsFromProduct(product) {
  const variant = product.variants[0]
  const soft = []
  if (/\bcotton\b/i.test(product.detail_desc)) soft.push({ id: 's1', text: 'cotton' })
  if (/relaxed fit/i.test(product.detail_desc)) soft.push({ id: 's2', text: 'relaxed fit' })
  return { raw_request: `${product.category}, ${variant.color}, size ${variant.size}, within the listed price`,
    hard: { category: product.category, color: colorSet(variant.color), size: variant.size, max_price: variant.price, qty: 1 }, soft }
}
