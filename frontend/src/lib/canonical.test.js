import { expect, test } from 'vitest'
import { canonicalHash, canonicalJSON, signedMandate } from './canonical'

test('matches the shared contract cart hash', async () => {
  const cart = { intent_id: 'int_7f3a', seller_id: 'sel_03',
    items: [{ variant_id: 'var_0108775015_M', product_id: 'prd_0108775', qty: 1, unit_price: 4999 }],
    total: 4999, currency: 'SGD' }
  expect(await canonicalHash(cart)).toBe('sha256:6b88e71b7ee718828711c0ea441b0887732e4538a3e9afc18d511dcbbf87e225')
})

test('sorts UTF-16 keys, preserves array order and does not normalize Unicode', async () => {
  expect(canonicalJSON({ '\uE000': 1, '😀': 2, a: [2, 1] })).toBe('{"a":[2,1],"😀":2,"\uE000":1}')
  expect(await canonicalHash({ a: 1, b: 2 })).toBe(await canonicalHash({ b: 2, a: 1 }))
  expect(await canonicalHash('é')).not.toBe(await canonicalHash('e\u0301'))
})

test.each([1.5, Number.MAX_SAFE_INTEGER + 1, NaN, Infinity, undefined, '\ud800', { '\ud800': 1 }, new Date()])('rejects values outside the signed-payload contract: %s', (value) => {
  expect(() => canonicalJSON(value)).toThrow()
})

test('signs only immutable mandate fields', () => {
  const mandate = { intent_id: 'int_1', user_id: 'usr_01', mode: 'confirm', hard: {}, soft: [], seller_allowlist: null, expires_at: '2026-11-01T16:00:00Z', status: 'REGISTERED', signature: null, checkout_hash: null }
  expect(Object.keys(signedMandate(mandate))).toEqual(['intent_id', 'user_id', 'mode', 'hard', 'soft', 'seller_allowlist', 'expires_at'])
})
