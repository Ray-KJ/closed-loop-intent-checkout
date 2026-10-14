import { request, newId, addEvent, transition, transfer, balance } from './store'
import { categories } from '../mocks/products'
import { makeDraft, welcomeMessage } from '../mocks/agent'
import { parseRequirements, validateRequirements, checkIntent } from './requirements'
import { isoTime, validateExpiry } from '../lib/authorization'
import { AUTHORIZATION_STATUS as A, AGENT_MODE as M, TERMINAL_STATES } from '../lib/status'
import { canonicalHash, signedMandate } from '../lib/canonical'

function requireUser(state) {
  if (!state.user) throw new Error('Sign in to your demo account first.')
  return state.user
}
export const getUser = () => request((state) => state.user)
export function signIn({ email, password, confirmPassword }, creating = false) {
  return request((state) => {
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) throw new Error('Enter a valid email address.')
    if (password.length < 8) throw new Error('Use at least 8 characters for your password.')
    if (creating && password !== confirmPassword) throw new Error('Passwords do not match.')
    let user = state.accounts.find((account) => account.email === email)
    if (creating && user) throw new Error('This demo account already exists. Sign in instead.')
    if (!user) {
      user = { user_id: newId('usr'), email, hasPasskey: false }
      state.accounts.push(user)
      seedDemoWallet(state, user.user_id)
    }
    state.user = user
    return user // Demo identity only; no password is stored and no real session is created.
  })
}
export const signOut = () => request((state) => { state.user = null; return null })
export const createPasskey = () => request((state) => {
  const user = requireUser(state)
  user.hasPasskey = true
  state.accounts.find((account) => account.user_id === user.user_id).hasPasskey = true
  return user
})
export const getSellers = () => request((state) => ({ sellers: state.sellers }))

/** Initial account funds; purchase and refund transfers use the shared ledger helper. */
function seedDemoWallet(state, userId) {
  const ref = newId('txn')
  const at = isoTime()
  state.transfers.push({ transfer_id: ref, kind: 'seed', order_id: null,
    idempotency_key: `seed:${userId}`, from: 'seed', to: `wallet:${userId}`, amount: 20000 })
  state.ledger.push(
    { entry_id: newId('ent'), account: 'seed', amount: -20000, ref, at },
    { entry_id: newId('ent'), account: `wallet:${userId}`, amount: 20000, ref, at },
  )
}

function find(records, key, value, label) {
  const record = records.find((item) => item[key] === value)
  if (!record) throw new Error(`${label} not found. It may no longer be available.`)
  return record
}

function publicProduct(state, product, variants = product.variants) {
  return { ...product, seller_name: state.sellers.find((seller) => seller.seller_id === product.seller_id)?.name || product.seller_id, variants: variants.map(({ stock: _stock, ...variant }) => variant) }
}

function searchProducts(state, filters = {}, sellerAllowlist = null) {
  const allowed = ['q', 'category', 'color', 'size', 'max_price']
  if (Object.keys(filters).some((key) => !allowed.includes(key))) throw new Error('Unsupported search parameter.')
  const clean = Object.fromEntries(Object.entries(filters).map(([key, value]) => [key, typeof value === 'string' ? value.trim() || null : value]))
  if (clean.category && !categories.includes(clean.category)) throw new Error('Choose a supported clothing category.')
  if (clean.max_price != null && (!Number.isSafeInteger(clean.max_price) || clean.max_price < 0)) throw new Error('Search price must be non-negative integer cents.')
  const colors = [...new Set(state.products.flatMap((product) => product.variants.map((variant) => variant.color)))]
  if (clean.color && !colors.includes(clean.color)) throw new Error(`Unknown color. Choose ${colors.join(', ')}.`)
  const words = (clean.q || '').toLowerCase().split(/\s+/).filter(Boolean)
  return state.products.filter((product) => (sellerAllowlist === null || sellerAllowlist.includes(product.seller_id)) && (!clean.category || product.category === clean.category) &&
    words.every((word) => `${product.prod_name} ${product.detail_desc}`.toLowerCase().includes(word)))
    .map((product) => ({ ...product, variants: product.variants.filter((variant) => variant.stock > 0 &&
      (!clean.color || variant.color === clean.color) && (!clean.size || variant.size === clean.size) &&
      (clean.max_price == null || variant.price <= clean.max_price)).sort((a, b) => a.variant_id.localeCompare(b.variant_id)) }))
    .filter((product) => product.variants.length).sort((a, b) => a.product_id.localeCompare(b.product_id)).slice(0, 20)
}

export const getCatalogueOptions = () => request((state) => ({ categories,
  colors: [...new Set(state.products.flatMap((product) => product.variants.map((variant) => variant.color)))].sort(),
  sizes: [...new Set(state.products.flatMap((product) => product.variants.map((variant) => variant.size)))].sort() }))
export const getProducts = (filters = {}) => request((state) => ({ products: searchProducts(state, filters).map((product) => publicProduct(state, product)) }))
export const getProduct = (productId) => request((state) => publicProduct(state, find(state.products, 'product_id', productId, 'Product')))

export const getAgentSetup = (productId, variantId) => request((state) => {
  const original = productId ? find(state.products, 'product_id', productId, 'Product') : null
  if (variantId && !original) throw new Error('Choose a product for this variant.')
  const variant = original && (variantId ? find(original.variants, 'variant_id', variantId, 'Variant') : original.variants.find((item) => item.stock > 0))
  if (original && (!variant || variant.stock <= 0)) throw new Error('This starting variant is out of stock. Choose another product.')
  const product = original ? { ...original, variants: [variant] } : null
  const saved = state.agentDraft && state.user && state.agentDraft.user_id === state.user.user_id &&
    (state.agentDraft.draft.referenceProductId ?? null) === (productId || null) &&
    (state.agentDraft.draft.referenceVariantId ?? null) === (variant?.variant_id ?? null) ? state.agentDraft : null
  return { draft: saved?.draft || makeDraft(product), messages: saved?.messages,
    product: product ? publicProduct(state, product) : null, message: welcomeMessage, categories, sellers: state.sellers,
    colors: [...new Set(state.products.flatMap((item) => item.variants.map((entry) => entry.color)))].sort() }
})
export const saveAgentDraft = (draft, messages) => request((state) => {
  const user = requireUser(state)
  validateRequirements(draft)
  validateExpiry(draft.expires_at)
  if (draft.seller_allowlist !== null) for (const sellerId of draft.seller_allowlist) find(state.sellers, 'seller_id', sellerId, 'Store')
  if (draft.referenceProductId) {
    const product = find(state.products, 'product_id', draft.referenceProductId, 'Product')
    if (draft.referenceVariantId) find(product.variants, 'variant_id', draft.referenceVariantId, 'Variant')
  } else if (draft.referenceVariantId) throw new Error('Choose a product for this variant.')
  if (!Array.isArray(messages) || messages.some((entry) => !['agent', 'user'].includes(entry.role) || typeof entry.text !== 'string')) throw new Error('Invalid conversation.')
  state.agentDraft = { user_id: user.user_id, draft: structuredClone(draft), messages: structuredClone(messages) }
  return true
})
export const sendAgentMessage = (message, draft) => request(() => {
  if (!message.trim()) throw new Error('Write a request first.')
  return { patch: parseRequirements(message, draft), reply: 'I’ve separated your structured limits from the requirements that need evidence. Review both before signing. This is a simulated parser.' }
})

function requirePasskey(state) {
  const user = requireUser(state)
  if (!user.hasPasskey) throw new Error('Create a signing passkey in Settings first.')
  return user
}
function mandateFor(state, id) {
  const mandate = find(state.authorizations, 'intent_id', id, 'Authorization')
  if (mandate.user_id !== requireUser(state).user_id) throw new Error('This authorization belongs to another demo account.')
  return mandate
}
function requireStage(mandate, stage) {
  if (mandate.status === A.EXPIRED || [A.DRAFT, A.REGISTERED, A.APPROVED].includes(mandate.status) && Date.now() >= Date.parse(mandate.expires_at)) throw new Error('This authorization has expired. Create a new brief.')
  if (mandate.status !== stage) throw new Error('This action is unavailable at the current authorization stage.')
}
function publicAuthorization(state, mandate) {
  return { ...mandate, seller_details: state.sellers }
}
function validateStores(state, allowlist) {
  if (allowlist !== null) for (const id of allowlist) find(state.sellers, 'seller_id', id, 'Store')
}

export const createAuthorization = (draft) => request((state) => {
  const user = requireUser(state)
  validateRequirements(draft)
  validateStores(state, draft.seller_allowlist)
  validateExpiry(draft.expires_at)
  const created_at = isoTime()
  const mandate = { intent_id: newId('int'), user_id: user.user_id, raw_request: draft.raw_request.trim(),
    mode: draft.mode, hard: structuredClone(draft.hard), soft: structuredClone(draft.soft), seller_allowlist: draft.seller_allowlist === null ? null : [...draft.seller_allowlist].sort(),
    expires_at: draft.expires_at, status: A.DRAFT, signature: null, checkout_hash: null, created_at,
    log: [], run_events: [], latest_cart: null, verdict: null, order_id: null, approval_record: null }
  addEvent(mandate, 'user', 'Purchase brief created with your selected expiry date.', null, A.DRAFT)
  state.authorizations.unshift(mandate)
  state.preferences[mandate.intent_id] = draft.referenceProductId || null
  state.variantPreferences ??= {}
  state.variantPreferences[mandate.intent_id] = draft.referenceVariantId || null
  state.agentDraft = null
  return publicAuthorization(state, mandate)
})
export const getAuthorization = (id) => request((state) => publicAuthorization(state, mandateFor(state, id)))
export const getAuthorizations = () => request((state) => state.user ? state.authorizations
  .filter((item) => item.user_id === state.user.user_id)
  .map((item) => ({ ...publicAuthorization(state, item), can_revoke: !TERMINAL_STATES.includes(item.status) && (item.status !== A.FULFILLING || !state.orders.find((order) => order.order_id === item.order_id)?.shipped_at) })) : [])
export const updateAuthorization = (id, changes) => request((state) => {
  const mandate = mandateFor(state, id)
  requireStage(mandate, A.DRAFT)
  if (Object.keys(changes).some((key) => !['hard', 'soft', 'seller_allowlist', 'expires_at'].includes(key))) throw new Error('Only requirements, allowed stores and expiry can be edited before registration.')
  validateRequirements({ ...mandate, ...changes })
  validateStores(state, Object.hasOwn(changes, 'seller_allowlist') ? changes.seller_allowlist : mandate.seller_allowlist)
  validateExpiry(Object.hasOwn(changes, 'expires_at') ? changes.expires_at : mandate.expires_at)
  Object.assign(mandate, structuredClone(changes))
  if (mandate.seller_allowlist !== null) mandate.seller_allowlist.sort()
  return publicAuthorization(state, mandate)
})
export const registerAuthorization = (id) => request(async (state) => {
  const mandate = mandateFor(state, id)
  requireStage(mandate, A.DRAFT)
  const challenge = await canonicalHash(signedMandate(mandate))
  mandate.registered_hash = challenge
  transition(mandate, A.REGISTERED, 'user', 'Structured brief confirmed; ready for a signing passkey.')
  return { mandate, challenge, simulated: true }
})
export const approveAuthorization = (id) => request(async (state) => {
  const user = requirePasskey(state)
  const mandate = mandateFor(state, id)
  const hash = await canonicalHash(signedMandate(mandate))
  if (mandate.status === A.APPROVED && mandate.signature && mandate.signed_hash === hash) return mandate
  requireStage(mandate, A.REGISTERED)
  if (mandate.registered_hash !== hash) throw new Error('The confirmed brief changed. Create a new authorization.')
  mandate.signature = { credential_id: `demo_${user.user_id}`, authenticator_data: 'simulated', client_data_json: 'simulated', signature: 'simulated' }
  mandate.signed_hash = hash
  transition(mandate, A.APPROVED, 'user', 'Authorization signed with a simulated passkey. Agent has not started yet.')
  return publicAuthorization(state, mandate)
})
async function checkout(state, mandate, cart, approval = null) {
  requireStage(mandate, A.APPROVED)
  if (await canonicalHash(signedMandate(mandate)) !== mandate.signed_hash) throw new Error('Signed authorization content changed. Create a new authorization.')
  const hash = await canonicalHash(cart)
  if (hash !== mandate.checkout_hash) throw new Error('The cart changed after checking or approval.')
  if (mandate.seller_allowlist !== null && !mandate.seller_allowlist.includes(cart.seller_id)) throw new Error('This store is not allowed by the signed authorization.')
  if (mandate.mode === M.AUTO) {
    if (mandate.verdict?.overall !== 'pass' || mandate.verdict.intent_id !== mandate.intent_id || mandate.verdict.cart_hash !== hash) throw new Error('Autonomous checkout requires a passing verdict for this exact cart.')
  } else if (!approval || approval.intent_id !== mandate.intent_id || approval.cart_hash !== hash || approval.credential_id !== `demo_${state.user.user_id}`) throw new Error('Approve this exact cart with your signing passkey first.')
  const item = cart.items[0]
  const product = find(state.products, 'product_id', item.product_id, 'Product')
  const variant = find(product.variants, 'variant_id', item.variant_id, 'Variant')
  if (variant.price !== item.unit_price || variant.stock < item.qty || cart.total !== variant.price * item.qty || cart.seller_id !== product.seller_id) throw new Error('Price or stock changed. Run the agent again.')
  if (await canonicalHash(publicProduct(state, product, [variant])) !== mandate.product_hash) throw new Error('Product details changed. Run the agent again.')
  const order_id = newId('ord')
  transfer(state, `wallet:${mandate.user_id}`, 'escrow', cart.total, 'hold', order_id)
  state.orders.unshift({ order_id, intent_id: mandate.intent_id, cart_hash: hash, amount: cart.total, escrow: 'HELD', shipped_at: null, delivered_at: null, created_at: isoTime(), cart: structuredClone(cart), verdict: structuredClone(mandate.verdict), product_snapshot: publicProduct(state, product), variant_snapshot: { color: variant.color, size: variant.size } })
  variant.stock -= item.qty
  mandate.order_id = order_id
  transition(mandate, A.FULFILLING, 'platform_ops', 'Checkout completed. Wallet funds moved into escrow.')
}
export const runAuthorization = (id) => request(async (state) => {
  const mandate = mandateFor(state, id)
  requireStage(mandate, A.APPROVED)
  if (await canonicalHash(signedMandate(mandate)) !== mandate.signed_hash) throw new Error('Signed authorization content changed.')
  const { hard } = mandate
  const quantity = hard.qty ?? 1
  const filters = { q: '', category: hard.category, color: hard.color, size: hard.size, max_price: hard.max_price === null ? null : Math.floor(hard.max_price / quantity) }
  const candidates = searchProducts(state, filters, mandate.seller_allowlist)
  const preferred = candidates.find((product) => product.product_id === state.preferences[id])
  const product = preferred || candidates[0]
  mandate.latest_cart = null
  mandate.verdict = null
  mandate.checkout_hash = null
  mandate.approval_record = null
  mandate.product_snapshot = null
  mandate.product_hash = null
  const search = { kind: 'search', filters, rationale: 'Search structured clothing requirements.' }
  mandate.run_events = [{ step: 1, actor: 'agent', proposal: search, results: candidates.map((candidate) => publicProduct(state, candidate)), at: isoTime() }]
  addEvent(mandate, 'agent', `Searched the catalogue: ${candidates.length} matching product(s).`)
  if (!product) {
    mandate.run_note = 'No in-stock product matches the structured filters. No funds were moved. Adjust the brief in a new authorization or revoke this one.'
    return publicAuthorization(state, mandate)
  }
  const variant = product.variants.find((item) => item.variant_id === state.variantPreferences?.[id]) || product.variants[0]
  const actual = find(find(state.products, 'product_id', product.product_id, 'Product').variants, 'variant_id', variant.variant_id, 'Variant')
  const cart = { intent_id: mandate.intent_id, seller_id: product.seller_id,
    items: [{ variant_id: variant.variant_id, product_id: product.product_id, qty: quantity, unit_price: variant.price }], total: variant.price * quantity, currency: 'SGD' }
  const cart_hash = await canonicalHash(cart)
  mandate.run_events.push({ step: 2, actor: 'agent', proposal: { kind: 'pick', variant_id: variant.variant_id, qty: quantity, rationale: 'Select a matching clothing variant for inspection.' }, results: [], at: isoTime() })
  mandate.latest_cart = cart
  mandate.product_snapshot = publicProduct(state, product, [actual])
  mandate.product_hash = await canonicalHash(mandate.product_snapshot)
  mandate.verdict = checkIntent(mandate, product, actual, cart_hash)
  addEvent(mandate, 'rule_engine', `Intent check: ${mandate.verdict.overall}. Review each requirement and its evidence.`)
  if (mandate.mode === M.AUTO && mandate.verdict.overall === 'pass') {
    mandate.checkout_hash = cart_hash
    await checkout(state, mandate, cart)
    mandate.run_note = 'Every requirement passed. The order is in progress and wallet funds are in escrow.'
  } else mandate.run_note = mandate.mode === M.CONFIRM ? 'Review the proposed cart and verdicts before approving with your passkey. No funds have moved.' : 'Automatic checkout blocked: at least one requirement failed or could not be verified. No funds have moved.'
  return publicAuthorization(state, mandate)
})
export const approveCart = (id, { idempotencyKey } = {}) => request(async (state) => {
  const user = requirePasskey(state)
  const mandate = mandateFor(state, id)
  if (mandate.approval_record?.idempotency_key === idempotencyKey && idempotencyKey && mandate.order_id) return publicAuthorization(state, mandate)
  requireStage(mandate, A.APPROVED)
  if (mandate.mode !== M.CONFIRM || !mandate.latest_cart || !mandate.verdict) throw new Error('Run the confirmation-mode agent before approving a cart.')
  const hash = await canonicalHash(mandate.latest_cart)
  if (mandate.verdict.intent_id !== mandate.intent_id || mandate.verdict.cart_hash !== hash) throw new Error('The cart changed. Run the agent again before approving.')
  mandate.approval_record = { intent_id: mandate.intent_id, cart_hash: hash, credential_id: `demo_${user.user_id}`, assertion: { authenticator_data: 'simulated', client_data_json: 'simulated', signature: 'simulated' }, approved_at: isoTime(), idempotency_key: idempotencyKey || newId('req') }
  mandate.checkout_hash = hash
  await checkout(state, mandate, mandate.latest_cart, mandate.approval_record)
  return publicAuthorization(state, mandate)
})
export const revokeAuthorization = (id) => request((state) => {
  const mandate = mandateFor(state, id)
  if (mandate.status === A.EXPIRED) return publicAuthorization(state, mandate) // Already expired is a successful revoke response.
  if (TERMINAL_STATES.includes(mandate.status)) throw new Error('This authorization has already finished; this action is unavailable at the current authorization stage.')
  if (mandate.status === A.FULFILLING) {
    const order = find(state.orders, 'order_id', mandate.order_id, 'Order')
    if (order.shipped_at) throw new Error('This order has shipped. Use delivery review or a dispute instead.')
    transfer(state, 'escrow', `wallet:${mandate.user_id}`, order.amount, 'refund', order.order_id)
    order.escrow = 'REFUNDED'
    const variant = state.products.flatMap((product) => product.variants).find((item) => item.variant_id === order.cart.items[0].variant_id)
    variant.stock += order.cart.items[0].qty
  }
  transition(mandate, A.REVOKED, 'user', 'Authorization revoked; any unshipped escrow was refunded to the wallet.')
  return publicAuthorization(state, mandate)
})

export const getOrders = () => request((state) => state.user ? state.orders.filter((order) => state.authorizations.find((mandate) => mandate.intent_id === order.intent_id)?.user_id === state.user.user_id).map((order) => orderView(state, order)) : [])
export const getOrder = (id) => request((state) => orderView(state, find(state.orders, 'order_id', id, 'Order')))
export const markShipped = (id) => request((state) => {
  const order = find(state.orders, 'order_id', id, 'Order')
  const mandate = mandateFor(state, order.intent_id)
  requireStage(mandate, A.FULFILLING)
  if (order.shipped_at || order.escrow !== 'HELD') throw new Error('This order cannot be shipped again.')
  order.shipped_at = isoTime()
  addEvent(mandate, 'platform_ops', 'Demo shipment recorded. Revocation is now unavailable.')
  return orderView(state, order)
})
export const markDelivered = (id, { matches }) => request((state) => {
  const order = find(state.orders, 'order_id', id, 'Order')
  const mandate = mandateFor(state, order.intent_id)
  requireStage(mandate, A.FULFILLING)
  if (!order.shipped_at || order.delivered_at || order.escrow !== 'HELD' || typeof matches !== 'boolean') throw new Error('Ship the order before recording a delivery outcome.')
  order.delivered_at = isoTime()
  transfer(state, 'escrow', matches ? `seller:${order.cart.seller_id}` : `wallet:${mandate.user_id}`, order.amount, matches ? 'release' : 'refund', order.order_id)
  order.escrow = matches ? 'RELEASED' : 'REFUNDED'
  transition(mandate, matches ? (order.verdict || mandate.verdict).overall === 'pass' ? A.COMPLETED : A.COMPLETED_WITH_EXCEPTIONS : A.FAILED, 'platform_ops', matches ? 'Delivery confirmed against the approved purchase. Escrow released to the seller.' : 'Delivery mismatch dispute resolved with a refund to the wallet.')
  return orderView(state, order)
})
export const getWallet = () => request((state) => {
  const account = `wallet:${requireUser(state).user_id}`
  return { balance: balance(state, account), currency: 'SGD', entries: state.ledger.filter((entry) => entry.account === account).toReversed(), escrow: state.orders.filter((order) => state.authorizations.find((mandate) => mandate.intent_id === order.intent_id)?.user_id === state.user.user_id && order.escrow === 'HELD').reduce((sum, order) => sum + order.amount, 0) }
})
export const addDemoFunds = (amount, idempotencyKey = newId('req')) => request((state) => {
  transfer(state, 'seed', `wallet:${requireUser(state).user_id}`, amount, 'seed', null, idempotencyKey)
  return { balance: balance(state, `wallet:${state.user.user_id}`) }
})

function orderView(state, order) {
  const mandate = mandateFor(state, order.intent_id)
  // A purchased item must remain viewable even if its current listing is removed.
  const item = order.cart.items[0]
  const liveProduct = !order.product_snapshot || !order.variant_snapshot
    ? find(state.products, 'product_id', item.product_id, 'Product') : null
  const product = order.product_snapshot || publicProduct(state, liveProduct)
  const variant = order.variant_snapshot || find(liveProduct.variants, 'variant_id', item.variant_id, 'Variant')
  return { ...order, status: mandate.status, mode: mandate.mode,
    product: { ...product, seller_name: product.seller_name || state.sellers.find((seller) => seller.seller_id === product.seller_id)?.name || product.seller_id },
    variant: { color: variant.color, size: variant.size }, verdict: order.verdict || mandate.verdict, log: mandate.log }
}
