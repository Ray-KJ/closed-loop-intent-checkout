import { beforeEach, expect, test, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import WalletPage from './WalletPage'

const mode = vi.hoisted(() => ({ core: true }))
vi.mock('../api', () => ({ get isCoreMode() { return mode.core }, getWallet: vi.fn(), addDemoFunds: vi.fn() }))
vi.mock('../state/useUser', () => ({ useUser: () => ({ user: { user_id: 'usr_01' }, loading: false }) }))
vi.mock('../hooks/useResource', () => ({
  useResource: () => ({ data: { balance: 20000, escrow_held: 3999, entries: [] }, loading: false, error: '', reload: vi.fn() }),
  useAction: () => ({ pending: false, error: '', run: vi.fn() }),
}))
beforeEach(() => { mode.core = true })

test.each([true, false])('wallet keeps seed funding available without an unsupported Stripe action (Core: %s)', (core) => {
  mode.core = core
  const html = renderToStaticMarkup(<MemoryRouter><WalletPage /></MemoryRouter>)
  expect(html).toContain('SGD 200.00')
  expect(html).toContain('SGD 39.99')
  expect(html).toContain('Add demo funds')
  expect(html).toContain('Wallet history')
  expect(html).toContain(core ? 'Core credits your demo wallet through its ledger' : 'Local demo users start with SGD 200')
  expect(html).not.toContain('Stripe test mode')
  expect(html).not.toContain('Confirm test top-up')
  expect(html).not.toContain('Payment details go directly to Stripe')
})
