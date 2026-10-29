import { expect, test } from 'vitest'
import { rejectionMessage } from './agentProgress'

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
