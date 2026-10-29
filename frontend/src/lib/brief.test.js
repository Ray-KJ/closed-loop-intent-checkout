import { expect, test } from 'vitest'
import { makeDraft } from '../mocks/agent'
import { products } from '../mocks/products'
import { applyCollectionResult, briefReadiness, briefSummary, normalizeBrief, requireReadyBrief, resolvePurchaseSwitch, updateBrief, wireBrief } from './brief'

const options = { categories: ['Trousers', 'T-shirt', 'Dress'], sizes: ['XS', 'S', 'M', 'L', 'XL'], colors: ['Black', 'White', 'Off White', 'Light Blue'] }
function complete() {
  return [['category', 'Dress'], ['color', null], ['size', null], ['qty', 2], ['max_total', 5000], ['unit_max_price', 3000]].reduce((draft, [field, value]) => updateBrief(draft, field, value), makeDraft())
}
function result(draft, status = 'needs_input', confirmed = [], missing = []) {
  return { draft, status, confirmed_fields: confirmed, missing_fields: missing, reply: 'Check your proposed light colors.' }
}

test('new drafts have no invented quantity, budget or any-color/size permissions', () => {
  const draft = makeDraft()
  expect(draft.hard.qty).toBeNull(); expect(draft.hard.max_price).toBeNull()
  expect(briefSummary(draft)).toBe('')
  expect(briefReadiness(draft, options).missing).toEqual(['slot1.hard.category', 'slot1.hard.color', 'slot1.hard.size', 'slot1.hard.qty', 'budget'])
  expect(() => requireReadyBrief(draft)).toThrow('quantity')
})

test('product starting points suggest options but never authorize a quantity or listing-price budget', () => {
  const draft = makeDraft(products[0])
  expect(draft.hard.category).toBe(products[0].category)
  expect(draft.hard.qty).toBeNull(); expect(draft.hard.max_price).toBeNull()
  expect(wireBrief(draft).slots[0].hard).toMatchObject({ category: null, color: null, size: null, qty: null })
  expect(briefSummary(draft)).toBe('')
})

test('light colors and budget survive an incomplete response without category, size or quantity', () => {
  const data = result({ slots: [{ id: 'top', hard: { category: null, color: ['White', 'Off White', 'Light Blue'], size: null, qty: null, max_price: null }, soft: [] }], max_total: 5000 }, 'needs_input', ['top.hard.color', 'max_total'], ['top.hard.category', 'top.hard.size', 'top.hard.qty'])
  const { patch } = applyCollectionResult(makeDraft(), data)
  expect(patch.hard).toMatchObject({ qty: null, category: null, color: ['White', 'Off White', 'Light Blue'], max_price: 5000 })
  expect(briefReadiness(patch, options).ready).toBe(false)
  let next = updateBrief(patch, 'category', 'Dress')
  next = updateBrief(next, 'size', 'M'); next = updateBrief(next, 'qty', 1)
  expect(briefReadiness(next, options).ready).toBe(true)
  expect(wireBrief(next).slots[0].id).toBe('top')
})

test('unanswered null differs from explicit any, and deleting the last color never grants any', () => {
  let draft = complete()
  expect(briefReadiness(draft, options).ready).toBe(true)
  draft = updateBrief(draft, 'color', [])
  expect(briefReadiness(draft, options).ready).toBe(false)
  expect(draft.collection.confirmed_fields).not.toContain('slot1.hard.color')
  expect(wireBrief(draft).slots[0].hard.color).toBeNull()
  draft = updateBrief(draft, 'color', null)
  expect(briefReadiness(draft, options).ready).toBe(true)
  draft = updateBrief(draft, 'size', null, { confirmed: false })
  expect(briefReadiness(draft, options).missing).toContain('slot1.hard.size')
})

test('legacy saved defaults require fresh confirmation and do not carry old book/update text into a summary', () => {
  const { collection: _collection, ...legacy } = complete()
  legacy.raw_request = 'Buy a book called Little Prince\nUpdate: buy a dress'
  const restored = normalizeBrief(legacy)
  expect(restored.needs_reconfirmation).toBe(true)
  expect(restored.hard.qty).toBeNull(); expect(restored.hard.max_price).toBeNull()
  expect(restored.raw_request).toBe('')
})

test('out-of-scope turns preserve the supported brief and never appear in its purchase summary', () => {
  const before = complete()
  const { patch } = applyCollectionResult(before, { ...result({ slots: [], max_total: null }, 'out_of_scope'), reply: 'Books are not supported.' })
  expect(patch.hard).toEqual(before.hard)
  expect(patch.raw_request).toBe(briefSummary(before))
  expect(patch.raw_request).not.toContain('Books')
  expect(briefReadiness(patch, options).ready).toBe(false)
  expect(briefReadiness(updateBrief(patch, 'category', 'Dress'), options).ready).toBe(true)
})

test('category switches block review and offer explicit reuse or reset', () => {
  const initial = complete()
  const switching = { ...initial, hard: { ...initial.hard, category: 'Trousers' }, collection: { ...initial.collection, status: 'confirm_switch', pending_switch: true, missing_fields: ['purchase_scope'] } }
  expect(briefReadiness(switching, options).ready).toBe(false)
  const kept = resolvePurchaseSwitch(switching, true)
  expect(briefReadiness(kept, options).ready).toBe(true)
  const fresh = resolvePurchaseSwitch(switching, false)
  expect(fresh.hard.category).toBe('Trousers'); expect(fresh.hard.qty).toBeNull()
  expect(fresh.hard.max_price).toBeNull(); expect(fresh.unit_max_price).toBeNull()
  expect(briefReadiness(fresh, options).ready).toBe(false)
})

test('quantity edits and clearing one cap preserve the other explicit ceiling', () => {
  let draft = updateBrief(complete(), 'qty', 3)
  expect(wireBrief(draft)).toMatchObject({ max_total: 5000, slots: [{ hard: { qty: 3, max_price: 3000 } }] })
  draft = updateBrief(draft, 'max_total', null, { confirmed: false })
  expect(briefReadiness(draft, options).ready).toBe(true)
  expect(wireBrief(draft)).toMatchObject({ max_total: null, slots: [{ hard: { max_price: 3000 } }] })
  draft = updateBrief(draft, 'unit_max_price', null, { confirmed: false })
  expect(briefReadiness(draft, options).missing).toContain('budget')
})

test('server ready cannot override missing decisions, unknown vocabulary or unconfirmed prefilled money', () => {
  const draft = { ...makeDraft(), hard: { category: 'Dress', color: null, size: null, qty: 1, max_price: 6000 } }
  expect(briefReadiness(draft, options).ready).toBe(false)
  expect(wireBrief(draft).max_total).toBeNull()
  expect(briefReadiness(updateBrief(complete(), 'color', ['Gold']), options).ready).toBe(false)
})

test('legacy, malformed and multi-product collection responses cannot replace the current brief', () => {
  const draft = complete()
  expect(() => applyCollectionResult(draft, wireBrief(draft))).toThrow('not enabled')
  expect(() => applyCollectionResult(draft, result({ slots: [], max_total: 5000 }))).toThrow('one product')
  expect(() => applyCollectionResult(draft, result({ ...wireBrief(draft), slots: [...wireBrief(draft).slots, ...wireBrief(draft).slots] }))).toThrow('one product')
  expect(briefReadiness(draft, options).ready).toBe(true)
})

test('creation text is reconstructed from current choices, with separate each/total amounts and no transcript', () => {
  const draft = updateBrief(complete(), 'color', ['Black', 'White'])
  draft.raw_request = 'Buy a book\nUpdate: anything'
  const text = requireReadyBrief(draft)
  expect(text).toBe('Buy 2 dresses, any size, in Black or White, at most SGD 30.00 each and SGD 50.00 in total.')
  expect(text).not.toMatch(/book|Update:/)
})

test.each(['preview', 'wire', 'array', 'metadata'])('old %s multi-size drafts require one size without losing other requirements', (format) => {
  const draft = complete()
  draft.soft = [{ id: 'material', text: 'cotton' }]
  if (format === 'preview') draft.preview_sizes = ['S', 'M']
  if (format === 'wire') draft.hard.size_allowlist = ['S', 'M']
  if (format === 'array') draft.hard.size = ['S', 'M']
  if (format === 'metadata') draft.collection.missing_fields = ['size_support']
  draft.collection.confirmed_fields.push('slot1.hard.size_allowlist')
  const restored = normalizeBrief(JSON.parse(JSON.stringify(draft)))
  expect(restored).not.toHaveProperty('preview_sizes')
  expect(restored.hard).not.toHaveProperty('size_allowlist')
  expect(restored.needs_size_selection).toBe(true)
  expect(restored.hard).toMatchObject({ category: 'Dress', color: null, size: null, qty: 2, max_price: 5000 })
  expect(restored.unit_max_price).toBe(3000)
  expect(restored.soft).toEqual(draft.soft)
  expect(restored.collection.confirmed_fields).not.toContain('slot1.hard.size')
  expect(restored.collection.confirmed_fields).not.toContain('slot1.hard.size_allowlist')
  expect(briefSummary(restored)).not.toMatch(/Size|Any size/)
  expect(briefReadiness(restored, options)).toEqual({ ready: false, missing: ['slot1.hard.size'] })
  expect(wireBrief(draft).slots[0].hard).toEqual({ category: 'Dress', color: null, size: null, qty: 2, max_price: 3000 })
  expect(() => requireReadyBrief(draft)).toThrow('one size')
  expect(normalizeBrief(restored)).toEqual(restored)
  expect(resolvePurchaseSwitch(restored, true).needs_size_selection).toBe(true)
  expect(resolvePurchaseSwitch(restored, false)).not.toHaveProperty('needs_size_selection')
})

test('choosing one size or explicit any resolves a migrated draft; clearing remains unanswered', () => {
  const preview = { ...complete(), preview_sizes: ['S', 'M'] }
  const single = updateBrief(preview, 'size', 'S')
  expect(single).not.toHaveProperty('needs_size_selection')
  expect(wireBrief(single).slots[0].hard.size).toBe('S')
  expect(briefReadiness(single, options).ready).toBe(true)
  const empty = updateBrief(single, 'size', null, { confirmed: false })
  expect(briefReadiness(empty, options).ready).toBe(false)
  const any = updateBrief(empty, 'size', null)
  expect(wireBrief(any).slots[0].hard.size).toBeNull()
  expect(briefReadiness(any, options).ready).toBe(true)
})

test('pending scalar size responses do not grant any, and unsupported response fields are rejected', () => {
  const current = complete()
  const data = result(wireBrief(current), 'needs_input', current.collection.confirmed_fields.filter((path) => path !== 'slot1.hard.size'), ['slot1.hard.size'])
  data.draft.slots[0].hard.size = null
  const { patch } = applyCollectionResult(current, data)
  expect(patch.collection.confirmed_fields).not.toContain('slot1.hard.size')
  expect(() => requireReadyBrief(patch)).toThrow('one size')
  const invalid = structuredClone(data)
  invalid.draft.slots[0].hard.size_allowlist = ['M', 'S']
  expect(() => applyCollectionResult(patch, invalid)).toThrow('unsupported size choices')
  const unconfirmed = structuredClone(data)
  unconfirmed.confirmed_fields.push('slot1.hard.size_allowlist')
  expect(() => applyCollectionResult(patch, unconfirmed)).toThrow('invalid field confirmations')
  expect(applyCollectionResult(patch, { ...data, status: 'ready', confirmed_fields: current.collection.confirmed_fields }).patch.hard.size).toBeNull()
  expect(() => applyCollectionResult(patch, { collection: data })).toThrow('not enabled')
})
