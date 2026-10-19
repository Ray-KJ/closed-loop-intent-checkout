import { expect, test } from 'vitest'
import { canRevokeAuthorization } from './purchase'
import { mandateView } from '../api/views'

test('expiry hides revocation even when stored status or an old capability still allows it', () => {
  for (const status of ['DRAFT', 'REGISTERED', 'APPROVED', 'EXPIRED']) {
    expect(canRevokeAuthorization({ status, expired: true, can_revoke: true })).toBe(false)
  }
  expect(canRevokeAuthorization(null)).toBe(false)
  expect(canRevokeAuthorization({ status: 'APPROVED', expired: false, can_revoke: true })).toBe(true)
  expect(canRevokeAuthorization({ status: 'FULFILLING', expired: false, can_revoke: false })).toBe(false)
})

test('Core views preserve expiry and suppress revocation before the stored status catches up', () => {
  const view = mandateView({ mandate: { status: 'APPROVED', expired: true, max_total: 6000,
    slots: [{ id: 'slot1', hard: { max_price: null, qty: 1 }, soft: [] }] } })
  expect(view.status).toBe('APPROVED')
  expect(view.can_revoke).toBe(false)
})
