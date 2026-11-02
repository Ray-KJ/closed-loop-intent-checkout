import { expect, test } from 'vitest'
import { reasoningForDisplay, rejectionMessage } from './agentProgress'

const mandate = { slots: [{ id: 'top', hard: { category: 'T-shirt', qty: 2 } }], seller_details: [{ seller_id: 'a', name: 'Store A' }, { seller_id: 'b', name: 'Store B' }] }
const pick = { kind: 'pick', items: [{ slot: 'top', variant_id: 'missing_variant', qty: 3 }] }

test.each([
  [{ code: 'unknown_variant', item: 0 }, 'Item 1: the proposed variant was not found'],
  [{ code: 'unknown_slot', item: 0 }, 'Item 1: the selection does not match'],
  [{ code: 'duplicate_slot', slot: 'top' }, 'Item 1 (T-shirt): more than one variant'],
  [{ code: 'unfilled_slot', slot: 'top' }, 'Item 1 (T-shirt): no variant was selected'],
  [{ code: 'qty_mismatch', item: 0 }, 'quantity 3 was proposed; the authorization requires 2'],
  [{ code: 'mixed_sellers', sellers: ['a', 'b'] }, 'different stores (Store A, Store B)'],
  [{ code: 'invalid_filters', field: 'max_price' }, 'The unit price limit filter is invalid.'],
  [{ code: 'invalid_filters', field: 'seller_id' }, 'Unsupported search filter: “seller_id”.'],
  [{ code: 'invalid_filters', field: 'filters' }, 'The search filters are missing or invalid.'],
  [{ code: 'invalid_pick', item: 0 }, 'Item 1: the selection must include a product variant'],
  [{ code: 'invalid_pick' }, 'The proposed cart must contain a list'],
])('Core rejection %j has a readable explanation and the correct target', (reason, expected) => {
  expect(rejectionMessage(reason, pick, mandate)).toContain(expected)
})

test('unknown reasons and missing item metadata remain visible without crashing', () => {
  expect(rejectionMessage({ code: 'future_reason' })).toContain('future_reason')
  expect(rejectionMessage({ code: 'qty_mismatch', item: 3 }, {}, mandate)).toContain('Item 4')
  expect(rejectionMessage({ code: 'unknown_kind' }, { kind: 'checkout' })).toContain('“checkout” is not supported')
})

test.each([
  ['The price is 3999 cents, within the 4000-cent per-unit cap.', 'The price is SGD 39.99, within the SGD 40.00 per-unit cap.'],
  ['Within 4,000 SGD cents; priced at SGD 3999 cents.', 'Within SGD 40.00; priced at SGD 39.99.'],
  ['A 1-cent difference; 0 cents left.', 'A SGD 0.01 difference; SGD 0.00 left.'],
  ['4000‑cent cap and 3999 CENTS.', 'SGD 40.00 cap and SGD 39.99.'],
  ['9007199254740991 cents', 'SGD 90071992547409.91'],
])('reasoning converts only explicit integer-cent amounts: %s', (value, expected) => {
  expect(reasoningForDisplay(value)).toBe(expected)
  expect(reasoningForDisplay(expected)).toBe(expected)
})

test.each([
  'var_3999 and prd_4000; quantity 2; size M; 80% cotton.',
  'Per-unit cap 4000; max_total/qty = 4000. SGD 39.99 is allowed.',
  'var_3999 cents; SKU-4000 cents; 3999-centred pattern.',
  '3999.5 cents; 1e3 cents; 12,34 cents; 3999-4000 cents; -3999 cents.',
  '3999 to 4000 cents; 3999 and 4000 cents; 3999 or 4000 cents; 3999—4000 cents; 3999/4000 cents.',
  'USD 3999 cents; 4000 USD cents; EUR 4000-cent cap; usd 3999 cents; $3999 cents.',
  '9007199254740992 cents',
])('ambiguous numbers and other currencies remain verbatim: %s', (value) => {
  expect(reasoningForDisplay(value)).toBe(value)
})
