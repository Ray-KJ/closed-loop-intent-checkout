import { products, sellers } from '../mocks/products'
import { user } from '../mocks/user'
import { isoTime } from '../lib/authorization'
export const STORAGE_KEY = 'relay.demo.v2'
const INITIAL_BALANCE = 20000
function initialState() {
  return { schema: 2, catalogue_version: 2, user: structuredClone(user), accounts: [structuredClone(user)], sellers: structuredClone(sellers), products: structuredClone(products), authorizations: [], orders: [], agentDraft: null, preferences: {},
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
      return value
    }
  } catch { /* Keep the demo usable when storage is unavailable. */ }
  return null
}
let state = readStored() || initialState()
let queue = Promise.resolve()
export const newId = (prefix) => `${prefix}_${crypto.randomUUID().replaceAll('-', '').slice(0, 12)}`
export function addEvent(mandate, actor, reason, from = mandate.status, to = mandate.status) {
  mandate.log ??= []
  mandate.log.push({ intent_id: mandate.intent_id, from, to, actor, reason, at: isoTime() })
}
export function transition(mandate, to, actor, reason) {
  const from = mandate.status
  mandate.status = to
  addEvent(mandate, actor, reason, from, to)
}
function reconcile(snapshot) {
  for (const mandate of snapshot.authorizations) {
    if (['DRAFT', 'REGISTERED', 'APPROVED'].includes(mandate.status) && Date.now() >= Date.parse(mandate.expires_at)) {
      transition(mandate, 'EXPIRED', 'platform_ops', 'Authorization expired before checkout.')
    }
  }
}
/** Mock of a Core transaction: rejected operations never persist partial writes. */
export function request(operation) {
  const execute = async () => {
    await new Promise((resolve) => setTimeout(resolve, 80))
    const latest = readStored() || state
    reconcile(latest)
    state = latest
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)) } catch { /* In-memory fallback. */ }
    const working = structuredClone(state)
    const result = await operation(working)
    state = working
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)) } catch { /* In-memory fallback. */ }
    return structuredClone(result)
  }
  const task = () => globalThis.navigator?.locks ? navigator.locks.request(STORAGE_KEY, execute) : execute()
  const result = queue.then(task, task)
  queue = result.catch(() => {})
  return result
}
