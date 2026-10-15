import { products, sellers } from '../mocks/products'
import { user, demoUsers } from '../mocks/user'
import { isoTime } from '../lib/authorization'
export const STORAGE_KEY = 'relay.demo.v2'
const INITIAL_BALANCE = 20000
function initialState() {
  return { schema: 2, catalogue_version: 2, user: structuredClone(user), accounts: structuredClone(demoUsers), sellers: structuredClone(sellers), products: structuredClone(products), authorizations: [], orders: [], agentDraft: null, preferences: {},
    ledger: [
      { entry_id: 'ent_seed_source', account: 'seed', amount: -INITIAL_BALANCE, ref: 'txn_seed', at: isoTime() },
      { entry_id: 'ent_seed_wallet', account: `wallet:${user.user_id}`, amount: INITIAL_BALANCE, ref: 'txn_seed', at: isoTime() },
    ], transfers: [{ transfer_id: 'txn_seed', kind: 'seed', idempotency_key: 'initial-demo-balance' }] }
}
function readStored() {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY))
    if (value?.schema === 2 && ['products', 'authorizations', 'orders', 'ledger', 'accounts', 'transfers'].every((key) => Array.isArray(value[key]))) {
      if (value.catalogue_version !== 2) {
        value.sellers ??= []
        for (const seller of sellers) if (!value.sellers.some((item) => item.seller_id === seller.seller_id)) value.sellers.push(structuredClone(seller))
        for (const product of products) if (!value.products.some((item) => item.product_id === product.product_id)) value.products.push(structuredClone(product))
        value.catalogue_version = 2
      }
      // Preserve legacy identities and their purchases; add only missing predefined IDs.
      for (const demoUser of demoUsers) if (!value.accounts.some((account) => account.user_id === demoUser.user_id)) value.accounts.push(structuredClone(demoUser))
      return value
    }
  } catch { /* Keep the demo usable when storage is unavailable. */ }
  return null
}
const stored = readStored()
let state = stored || initialState()
// Seed an empty demo store once, outside request reads.
if (!stored) { try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)) } catch { /* In-memory fallback. */ } }
let queue = Promise.resolve()
export const newId = (prefix) => `${prefix}_${crypto.randomUUID().replaceAll('-', '').slice(0, 12)}`
export const balance = (state, account) => state.ledger.filter((entry) => entry.account === account).reduce((sum, entry) => sum + entry.amount, 0)
export function transfer(state, from, to, amount, kind, order_id = null, idempotency_key = null) {
  if (!Number.isSafeInteger(amount) || amount <= 0) throw new Error('Amount must be a positive integer in cents.')
  const previous = idempotency_key && state.transfers.find((item) => item.idempotency_key === idempotency_key)
  if (previous) {
    if (previous.from !== from || previous.to !== to || previous.amount !== amount || previous.kind !== kind) throw new Error('This request key was already used for a different transfer.')
    return previous.transfer_id
  }
  if (!['seed', 'stripe_in'].includes(from) && balance(state, from) < amount) throw new Error('Insufficient wallet balance. Add demo funds in Wallet.')
  if (!Number.isSafeInteger(balance(state, from) - amount) || !Number.isSafeInteger(balance(state, to) + amount)) throw new Error('Resulting account balance exceeds the safe integer range.')
  const ref = newId('txn')
  state.transfers.push({ transfer_id: ref, kind, order_id, idempotency_key, from, to, amount })
  state.ledger.push({ entry_id: newId('ent'), account: from, amount: -amount, ref, at: isoTime() }, { entry_id: newId('ent'), account: to, amount, ref, at: isoTime() })
  return ref
}
export function addEvent(mandate, actor, reason, from = mandate.status, to = mandate.status) {
  mandate.log ??= []
  mandate.log.push({ intent_id: mandate.intent_id, from, to, actor, reason, at: isoTime() })
}
export function transition(mandate, to, actor, reason) {
  const from = mandate.status
  mandate.status = to
  addEvent(mandate, actor, reason, from, to)
}
/** Mock of a Core transaction: rejected operations never persist partial writes. */
export function request(operation, { readOnly = false } = {}) {
  const execute = async () => {
    await new Promise((resolve) => setTimeout(resolve, 80))
    const latest = readStored() || state
    state = latest
    const working = structuredClone(state)
    try {
      const result = await operation(working)
      if (!readOnly) {
        state = working
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)) } catch { /* In-memory fallback. */ }
      }
      return structuredClone(result)
    } catch (error) {
      // Only an attempted transition can persist expiry, never a GET or partial checkout.
      if (error.expiredIntentId) {
        const mandate = state.authorizations.find((item) => item.intent_id === error.expiredIntentId)
        if (mandate && ['DRAFT', 'REGISTERED', 'APPROVED'].includes(mandate.status)) {
          transition(mandate, 'EXPIRED', 'platform_ops', 'Authorization expired before checkout.')
          try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)) } catch { /* In-memory fallback. */ }
        }
      }
      throw error
    }
  }
  const task = () => globalThis.navigator?.locks ? navigator.locks.request(STORAGE_KEY, execute) : execute()
  const result = queue.then(task, task)
  queue = result.catch(() => {})
  return result
}
