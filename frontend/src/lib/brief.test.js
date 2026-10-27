import { expect, test } from 'vitest'
import { makeDraft } from '../mocks/agent'
import { products } from '../mocks/products'
import { applyCollectionResult, briefReadiness, briefSummary, normalizeBrief, requireReadyBrief, resolvePurchaseSwitch, sizeChoices, updateBrief, updateBriefSizes, wireBrief } from './brief'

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
  const { patch } = applyCollectionResult(makeDraft(), { collection: data })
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

test('multiple sizes survive local save/reload without becoming any size or reaching existing wire types', () => {
  const draft = updateBriefSizes(complete(), ['S', 'M'])
  const restored = normalizeBrief(JSON.parse(JSON.stringify(draft)))
  expect(sizeChoices(restored)).toEqual(['M', 'S'])
  expect(restored.collection.confirmed_fields).not.toContain('slot1.hard.size')
  expect(briefSummary(restored)).toContain('Size options (UI preview): M or S')
  expect(briefReadiness(restored, options)).toEqual({ ready: false, missing: ['size_support'] })
  expect(() => wireBrief(restored)).toThrow('purchase preview')
  expect(wireBrief(restored, { collection: true }).slots[0].hard).toMatchObject({ size: null, size_allowlist: ['M', 'S'] })
  expect(() => requireReadyBrief(restored)).toThrow('purchasing support')
  expect(sizeChoices(resolvePurchaseSwitch(restored, true))).toEqual(['M', 'S'])
  expect(sizeChoices(resolvePurchaseSwitch(restored, false))).toEqual([])
})

test('leaving the size preview restores scalar compatibility; clearing choices is not explicit any', () => {
  const preview = updateBriefSizes(complete(), ['S', 'M'])
  const single = updateBriefSizes(preview, ['S'])
  expect(single).not.toHaveProperty('preview_sizes')
  expect(wireBrief(single).slots[0].hard.size).toBe('S')
  expect(single.collection.confirmed_fields).not.toContain('slot1.hard.size_allowlist')
  expect(briefReadiness(single, options).ready).toBe(true)
  const empty = updateBriefSizes(single, [])
  expect(sizeChoices(empty)).toEqual([])
  expect(briefReadiness(empty, options).ready).toBe(false)
  const any = updateBriefSizes(empty, null)
  expect(sizeChoices(any)).toBeNull()
  expect(wireBrief(any).slots[0].hard.size).toBeNull()
  expect(briefReadiness(any, options).ready).toBe(true)
})

test('chat alternatives are displayed and can be sent back without entering the formal mandate', () => {
  const current = complete()
  const data = result(wireBrief(current), 'needs_input', current.collection.confirmed_fields.filter((path) => path !== 'slot1.hard.size'), ['size_support'])
  data.draft.slots[0].hard = { ...data.draft.slots[0].hard, size: null, size_allowlist: ['M', 'S'] }
  data.confirmed_fields.push('slot1.hard.size_allowlist')
  const { patch } = applyCollectionResult(current, data)
  expect(sizeChoices(patch)).toEqual(['M', 'S'])
  expect(patch.hard).not.toHaveProperty('size_allowlist')
  expect(wireBrief(patch, { collection: true }).slots[0].hard.size_allowlist).toEqual(['M', 'S'])
  expect(() => requireReadyBrief(patch)).toThrow('purchasing support')
  const invalid = structuredClone(data)
  invalid.draft.slots[0].hard.size = 'M'
  expect(() => applyCollectionResult(patch, invalid)).toThrow('invalid requirements')
  const unconfirmed = structuredClone(data)
  unconfirmed.confirmed_fields = unconfirmed.confirmed_fields.filter((path) => !path.endsWith('.size_allowlist'))
  expect(() => applyCollectionResult(patch, unconfirmed)).toThrow('invalid size confirmations')
  expect(sizeChoices(updateBrief(patch, 'size', null))).toBeNull()
})
