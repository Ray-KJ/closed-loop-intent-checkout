import { TERMINAL_STATES } from '../lib/status'

export function singleFields(value) {
  if (!Array.isArray(value.slots) || value.slots.length !== 1) throw new Error('This frontend supports exactly one product per purchase. Core must return one slot.')
  const slot = value.slots[0]
  // The existing UI uses hard.max_price for the total budget. Keep the wire's
  // independent per-unit ceiling explicitly; never derive one limit from another.
  return { slot_id: slot.id, unit_max_price: slot.hard.max_price, hard: { ...slot.hard, max_price: value.max_total }, soft: slot.soft }
}
export function mandateView(data) {
  const mandate = data.mandate || data
  return { ...mandate, ...singleFields(mandate), ...Object.fromEntries(Object.entries(data).filter(([key]) => key !== 'mandate')),
    run_events: data.run_events || [], log: data.log || [],
    can_revoke: !mandate.expired && !TERMINAL_STATES.includes(mandate.status) && mandate.status !== 'FULFILLING' }
}
export function orderView(order) {
  if (!Array.isArray(order.items) || order.items.length !== 1) throw new Error('Core must return one purchased item for this frontend.')
  const item = order.items[0]
  const variant = { variant_id: item.variant_id, color: item.color, size: item.size, price: item.unit_price, image_url: item.image_url }
  return { ...order, log: order.log || [], product: { product_id: item.product_id, prod_name: item.prod_name, category: item.category,
    seller_id: order.seller_id, seller_name: order.seller_name, image_url: item.image_url, variants: [variant] }, variant,
    cart: { intent_id: order.intent_id, seller_id: order.seller_id, items: order.items, total: order.amount, currency: 'SGD' } }
}
export const walletView = (wallet) => ({ ...wallet, currency: 'SGD' })
