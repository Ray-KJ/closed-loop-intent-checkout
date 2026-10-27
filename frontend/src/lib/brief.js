// Chat drafts are editable, unsigned state. Null is unanswered unless explicitly confirmed.
import { colorSet } from './colors'

const hardFields = ['category', 'color', 'size', 'qty']
const pathFor = (draft, field) => `${draft.slot_id || 'slot1'}.hard.${field}`
export const emptyCollection = () => ({ version: 1, status: 'needs_input', confirmed_fields: [], missing_fields: [], pending_switch: false })
export const isConfirmed = (draft, field) => (draft.collection?.confirmed_fields || []).includes(field === 'max_total' ? field : pathFor(draft, field))
const positive = (value) => Number.isSafeInteger(value) && value > 0
// Unsigned collection prototype only; never serialize these as an unrestricted mandate.
export const hasSizePreview = (draft) => Array.isArray(draft.preview_sizes) && draft.preview_sizes.length > 0
export const sizeChoices = (draft) => hasSizePreview(draft) ? draft.preview_sizes : draft.hard.size ? [draft.hard.size] : isConfirmed(draft, 'size') ? null : []

export function updateBriefSizes(draft, choices) {
  const sizes = choices === null ? null : [...new Set(choices)].sort()
  const next = updateBrief(draft, 'size', sizes?.length === 1 ? sizes[0] : null, { confirmed: sizes === null || sizes.length === 1 })
  if (sizes?.length > 1) {
    next.preview_sizes = sizes
    next.collection.confirmed_fields.push(pathFor(next, 'size_allowlist'))
  }
  next.raw_request = briefSummary(next)
  return next
}

export function briefReadiness(draft, options) {
  const missing = []
  for (const field of hardFields) {
    const value = draft.hard[field]
    let valid = isConfirmed(draft, field) && (value !== null || ['color', 'size'].includes(field))
    if (field === 'qty') valid &&= positive(value) && value <= 99
    if (field === 'color' && value !== null) valid &&= Array.isArray(value) && value.length > 0 && (!options || value.every((color) => options.colors.includes(color)))
    if (field === 'category' && value !== null && options) valid &&= options.categories.includes(value)
    if (field === 'size' && value !== null && options) valid &&= options.sizes.includes(value)
    if (!valid) missing.push(pathFor(draft, field))
  }
  if (!(isConfirmed(draft, 'max_total') && positive(draft.hard.max_price)) && !(isConfirmed(draft, 'max_price') && positive(draft.unit_max_price))) missing.push('budget')
  if ([draft.hard.max_price, draft.unit_max_price].some((value) => value != null && !positive(value)) && !missing.includes('budget')) missing.push('budget')
  for (const path of draft.collection?.missing_fields || []) if (!missing.includes(path)) missing.push(path)
  if (hasSizePreview(draft)) {
    const index = missing.indexOf(pathFor(draft, 'size'))
    if (index !== -1) missing.splice(index, 1)
    missing.push('size_support')
  }
  const status = draft.collection?.status
  if (status === 'out_of_scope') missing.push('supported_request')
  if (status === 'confirm_switch' || draft.collection?.pending_switch) missing.push('purchase_scope')
  return { ready: missing.length === 0, missing: [...new Set(missing)] }
}

export function missingLabel(path) {
  if (path === 'size_support') return 'purchasing support for multiple accepted sizes (preview only); you can keep chatting and save your brief'
  if (path === 'budget') return 'a total budget or per-item cap'
  if (path === 'purchase_scope') return 'whether to keep the previous conditions or start fresh'
  if (path === 'supported_request') return 'a supported clothing request'
  return ({ category: 'clothing category', color: 'color selection (or explicitly any color)', size: 'size (or explicitly any size)', size_allowlist: 'available accepted sizes', qty: 'quantity', max_price: 'per-item price cap' })[path.split('.').at(-1)] || 'a purchase decision'
}

export function briefSummary(draft) {
  const { hard } = draft
  const parts = []
  if (isConfirmed(draft, 'category') && hard.category) parts.push(hard.category)
  if (isConfirmed(draft, 'qty') && positive(hard.qty)) parts.push(`Quantity: ${hard.qty}`)
  if (isConfirmed(draft, 'color')) parts.push(hard.color === null ? 'Any color' : `Colors: ${colorSet(hard.color).join(' or ')}`)
  if (hasSizePreview(draft)) parts.push(`Size options (UI preview): ${draft.preview_sizes.join(' or ')}`)
  else if (isConfirmed(draft, 'size')) parts.push(hard.size === null ? 'Any size' : `Size: ${hard.size}`)
  if (isConfirmed(draft, 'max_price') && positive(draft.unit_max_price)) parts.push(`Maximum per unit: SGD ${(draft.unit_max_price / 100).toFixed(2)}`)
  if (isConfirmed(draft, 'max_total') && positive(hard.max_price)) parts.push(`Total budget: SGD ${(hard.max_price / 100).toFixed(2)}`)
  if (draft.soft.length) parts.push(`Additional requirements: ${draft.soft.map((item) => item.text).join('; ')}`)
  return parts.join('. ')
}

export function normalizeBrief(draft) {
  const legacy = draft.collection?.version !== 1
  const result = { ...draft, startingProductId: draft.startingProductId ?? draft.referenceProductId ?? null, startingVariantId: draft.startingVariantId ?? draft.referenceVariantId ?? null, slot_id: draft.slot_id || 'slot1', unit_max_price: draft.unit_max_price ?? null,
    hard: { ...draft.hard, qty: draft.hard.qty ?? null, color: colorSet(draft.hard.color) },
    collection: draft.collection?.version === 1 ? structuredClone(draft.collection) : emptyCollection() }
  if (legacy) { result.hard.qty = null; result.hard.max_price = null; result.unit_max_price = null; result.needs_reconfirmation = true }
  if (hasSizePreview(result)) {
    result.hard.size = null
    result.collection.confirmed_fields = [...new Set([...result.collection.confirmed_fields.filter((path) => path !== pathFor(result, 'size')), pathFor(result, 'size_allowlist')])]
  }
  // Old saved prefills are suggestions until the shopper explicitly confirms them.
  result.raw_request = briefSummary(result)
  return result
}

export function updateBrief(draft, field, value, { confirmed = true } = {}) {
  const result = normalizeBrief(draft)
  if (field === 'size') {
    delete result.preview_sizes
    result.collection.confirmed_fields = result.collection.confirmed_fields.filter((path) => path !== pathFor(result, 'size_allowlist'))
    result.collection.missing_fields = result.collection.missing_fields.filter((path) => path !== 'size_support' && path !== pathFor(result, 'size_allowlist'))
  }
  if (field === 'max_total') result.hard.max_price = value
  else if (field === 'unit_max_price') result.unit_max_price = value
  else result.hard[field] = field === 'color' ? colorSet(value) : value
  if (field === 'category' && value !== draft.hard.category) { result.referenceProductId = null; result.referenceVariantId = null }
  const path = field === 'max_total' ? field : pathFor(result, field === 'unit_max_price' ? 'max_price' : field)
  const fields = new Set(result.collection.confirmed_fields)
  if (confirmed && !(field === 'color' && Array.isArray(value) && !value.length)) fields.add(path); else fields.delete(path)
  result.collection.confirmed_fields = [...fields]
  result.collection.missing_fields = result.collection.missing_fields.filter((missing) => missing !== path && !(missing === 'budget' && ['max_total', 'unit_max_price'].includes(field)))
  if (field === 'category' && result.collection.status === 'out_of_scope') result.collection.status = 'needs_input'
  result.raw_request = briefSummary(result)
  return result
}

export function wireBrief(draft, { collection = false } = {}) {
  if (hasSizePreview(draft) && !collection) throw new Error('Multiple sizes are a purchase preview pending backend support. You can keep chatting and save your brief; signing is not available yet.')
  const { hard } = draft
  return { slots: [{ id: draft.slot_id || 'slot1', hard: {
    category: isConfirmed(draft, 'category') ? hard.category : null,
    color: isConfirmed(draft, 'color') ? colorSet(hard.color) : null,
    size: isConfirmed(draft, 'size') ? hard.size : null,
    ...(collection && hasSizePreview(draft) ? { size_allowlist: [...draft.preview_sizes] } : {}),
    qty: isConfirmed(draft, 'qty') ? hard.qty : null, max_price: isConfirmed(draft, 'max_price') ? draft.unit_max_price ?? null : null,
  }, soft: draft.soft }], max_total: isConfirmed(draft, 'max_total') ? hard.max_price : null }
}

export function applyCollectionResult(draft, data) {
  const result = data?.collection || data
  if (!result || typeof result !== 'object') throw new Error('The chat returned an invalid response. Your brief is unchanged.')
  if (!result.draft || !['ready', 'needs_input', 'out_of_scope', 'confirm_switch'].includes(result.status) || !Array.isArray(result.confirmed_fields) || !Array.isArray(result.missing_fields) || typeof result.reply !== 'string') {
    throw new Error('The chat service has not enabled requirement collection yet. Your brief is unchanged. You can complete the form and review it, or try chat after the service is updated.')
  }
  if ([...result.confirmed_fields, ...result.missing_fields].some((path) => typeof path !== 'string' || !path.trim())) throw new Error('The chat returned invalid field metadata. Your brief is unchanged.')
  if (!Array.isArray(result.draft.slots) || result.draft.slots.length > 1 || (!result.draft.slots.length && result.status !== 'out_of_scope')) throw new Error('This purchase supports one product. The chat returned an invalid draft; your brief is unchanged.')
  let next = normalizeBrief(draft)
  if (result.status !== 'out_of_scope' && result.draft.slots.length) {
    const slot = result.draft.slots[0]
    if (!slot.id || !slot.hard || !Array.isArray(slot.soft)) throw new Error('The chat returned an invalid purchase draft.')
    const hard = slot.hard
    const sizes = hard.size_allowlist
    if (sizes != null && (!result.confirmed_fields.includes(`${slot.id}.hard.size_allowlist`) || result.confirmed_fields.includes(`${slot.id}.hard.size`))) throw new Error('The chat returned invalid size confirmations. Your brief is unchanged.')
    if (!['category', 'color', 'size', 'qty', 'max_price'].every((field) => Object.hasOwn(hard, field)) || !Object.hasOwn(result.draft, 'max_total') ||
        (hard.category !== null && typeof hard.category !== 'string') || (hard.size !== null && typeof hard.size !== 'string') ||
        (sizes != null && (hard.size !== null || !Array.isArray(sizes) || sizes.length < 2 || sizes.length > 5 || new Set(sizes).size !== sizes.length || sizes.some((size) => !['XS', 'S', 'M', 'L', 'XL'].includes(size)))) ||
        (hard.color !== null && (!Array.isArray(hard.color) || !hard.color.length || hard.color.some((color) => typeof color !== 'string' || !color.trim()))) ||
        [hard.qty, hard.max_price, result.draft.max_total].some((value) => value !== null && !positive(value)) ||
        slot.soft.some((item) => typeof item.id !== 'string' || !item.id || typeof item.text !== 'string' || !item.text.trim()) || new Set(slot.soft.map((item) => item.id)).size !== slot.soft.length) throw new Error('The chat returned invalid requirements. Your brief is unchanged.')
    next = { ...next, slot_id: slot.id, hard: { ...slot.hard, max_price: result.draft.max_total }, unit_max_price: slot.hard.max_price, soft: slot.soft }
    delete next.hard.size_allowlist
    if (sizes != null) next.preview_sizes = [...sizes].sort()
    else delete next.preview_sizes
    if (hard.category !== draft.hard.category) { next.referenceProductId = null; next.referenceVariantId = null }
    const allowed = new Set(['max_total', ...['category', 'color', 'size', 'size_allowlist', 'qty', 'max_price'].map((field) => `${slot.id}.hard.${field}`)])
    if (result.confirmed_fields.some((path) => !allowed.has(path))) throw new Error('The chat returned invalid field confirmations.')
  }
  next.collection = { version: 1, status: result.status,
    confirmed_fields: result.status === 'out_of_scope' ? next.collection.confirmed_fields : result.confirmed_fields,
    missing_fields: result.status === 'out_of_scope' ? [] : result.missing_fields,
    pending_switch: result.status === 'confirm_switch' }
  next.raw_request = briefSummary(next)
  return { patch: next, reply: result.reply }
}

export function resolvePurchaseSwitch(draft, keepConditions) {
  let result = normalizeBrief(draft)
  if (!keepConditions) {
    result = { ...result, hard: { category: draft.hard.category, color: null, size: null, qty: null, max_price: null }, unit_max_price: null, soft: [], referenceProductId: null, referenceVariantId: null, collection: emptyCollection() }
    if (result.hard.category) result.collection.confirmed_fields = [pathFor(result, 'category')]
    delete result.preview_sizes
  }
  result.collection = { ...result.collection, status: 'needs_input', pending_switch: false, missing_fields: [] }
  result.referenceProductId = null; result.referenceVariantId = null
  result.raw_request = briefSummary(result)
  return result
}

export function requireReadyBrief(draft) {
  const { ready, missing } = briefReadiness(draft)
  if (!ready) throw new Error(`Before reviewing, provide ${missing.map(missingLabel).join(', ')}.`)
  return briefRequest(draft)
}

export function briefRequest(draft) {
  const { hard } = draft
  const noun = hard.qty === 1 ? hard.category : ({ 'T-shirt': 'T-shirts', Trousers: 'pairs of trousers', Dress: 'dresses' })[hard.category]
  const choices = [`Buy ${hard.qty} ${noun}`, hard.size === null ? 'any size' : `size ${hard.size}`, hard.color === null ? 'any color' : `in ${colorSet(hard.color).join(' or ')}`]
  const limits = []
  if (draft.unit_max_price != null) limits.push(`SGD ${(draft.unit_max_price / 100).toFixed(2)} each`)
  if (hard.max_price != null) limits.push(`SGD ${(hard.max_price / 100).toFixed(2)} in total`)
  choices.push(`at most ${limits.join(' and ')}`)
  return `${choices.join(', ')}.${draft.soft.length ? ` Additional requirements: ${draft.soft.map((item) => item.text).join('; ')}.` : ''}`
}
