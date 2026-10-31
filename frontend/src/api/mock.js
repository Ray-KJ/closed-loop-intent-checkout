import { request, newId, addEvent, transition, transfer, balance } from './store'
import { categories } from '../mocks/products'
import { makeDraft, welcomeMessage } from '../mocks/agent'
import { validateRequirements, checkIntent } from './requirements'
import { normalizeBrief, requireReadyBrief } from '../lib/brief'
import { collectDemoMessage } from './mock-collection'
import { isoTime, validateExpiry, expiryFromInput, singaporeDate } from '../lib/authorization'
import { AUTHORIZATION_STATUS as A, AGENT_MODE as M, TERMINAL_STATES } from '../lib/status'
import { canonicalHash, signedMandate } from '../lib/canonical'
import { colorSet } from '../lib/colors'
import { demoUsers } from '../mocks/user'
import { runInProgress } from '../lib/purchase'

function requireUser(state) {
  if (!state.user) throw new Error('Sign in to your demo account first.')
  return state.user
}
export const getUser = () => request((state) => state.user, { readOnly: true })
export const getDemoUsers = () => request((state) => state.accounts.map(({ user_id, name, email }) => ({ user_id, name: name || demoUsers.find((user) => user.user_id === user_id)?.name || email, email })), { readOnly: true })
export const signIn = ({ user_id }) => request((state) => {
  const user = state.accounts.find((account) => account.user_id === user_id)
  if (!user) throw new Error('Choose a known demo user.')
  if (!state.ledger.some((entry) => entry.account === `wallet:${user.user_id}`)) seedDemoWallet(state, user.user_id)
  state.user = user
  return user
})
export const signOut = () => request((state) => { state.user = null; return null })
export const createPasskey = () => request((state) => {
  const user = requireUser(state)
  user.hasPasskey = true
  state.accounts.find((account) => account.user_id === user.user_id).hasPasskey = true
  return user
})
export const getSellers = () => request((state) => ({ sellers: state.sellers }), { readOnly: true })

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
  sizes: ['XS', 'S', 'M', 'L', 'XL'] }), { readOnly: true })
export const getProducts = (filters = {}) => request((state) => ({ products: searchProducts(state, filters).map((product) => publicProduct(state, product)) }), { readOnly: true })
export const getProduct = (productId) => request((state) => publicProduct(state, find(state.products, 'product_id', productId, 'Product')), { readOnly: true })

export const getAgentSetup = (productId, variantId) => request((state) => {
  const original = productId ? find(state.products, 'product_id', productId, 'Product') : null
  if (variantId && !original) throw new Error('Choose a product for this variant.')
  const variant = original && (variantId ? find(original.variants, 'variant_id', variantId, 'Variant') : original.variants.find((item) => item.stock > 0))
  if (original && (!variant || variant.stock <= 0)) throw new Error('This starting variant is out of stock. Choose another product.')
  const product = original ? { ...original, variants: [variant] } : null
  const saved = state.agentDraft && state.user && state.agentDraft.user_id === state.user.user_id &&
    (state.agentDraft.draft.startingProductId ?? state.agentDraft.draft.referenceProductId ?? null) === (productId || null) &&
    (state.agentDraft.draft.startingVariantId ?? state.agentDraft.draft.referenceVariantId ?? null) === (variant?.variant_id ?? null) ? state.agentDraft : null
  return { draft: saved ? normalizeBrief(saved.draft) : makeDraft(product), messages: saved?.messages, sizes: ['XS', 'S', 'M', 'L', 'XL'],
    product: product ? publicProduct(state, product) : null, message: welcomeMessage, categories, sellers: state.sellers,
    colors: [...new Set(state.products.flatMap((item) => item.variants.map((entry) => entry.color)))].sort() }
}, { readOnly: true })
export const saveAgentDraft = (draft, messages) => request((state) => {
  const user = requireUser(state)
  draft = normalizeBrief(draft)
  validateRequirements(draft, { allowIncomplete: true })
  validateColors(state, draft.hard)
  validateExpiry(draft.expires_at)
  if (draft.seller_allowlist !== null) for (const sellerId of draft.seller_allowlist) find(state.sellers, 'seller_id', sellerId, 'Store')
  if (draft.referenceProductId) {
    const product = find(state.products, 'product_id', draft.referenceProductId, 'Product')
    if (draft.referenceVariantId) find(product.variants, 'variant_id', draft.referenceVariantId, 'Variant')
  } else if (draft.referenceVariantId) throw new Error('Choose a product for this variant.')
  if (!Array.isArray(messages) || messages.some((entry) => !['agent', 'user'].includes(entry.role) || typeof entry.text !== 'string')) throw new Error('Invalid conversation.')
  state.agentDraft = { user_id: user.user_id, draft: normalizeBrief(draft), messages: structuredClone(messages) }
  return true
})
export const clearAgentDraft = () => request((state) => { if (state.agentDraft?.user_id === requireUser(state).user_id) state.agentDraft = null })
export const sendAgentMessage = (message, draft) => request((state) => {
  if (!message.trim()) throw new Error('Write a request first.')
  return collectDemoMessage(message, draft, { categories, sizes: ['XS', 'S', 'M', 'L', 'XL'], colors: [...new Set(state.products.flatMap((product) => product.variants.map((variant) => variant.color)))] })
})

function requirePasskey(state) {
  const user = requireUser(state)
  if (!user.hasPasskey) throw new Error('Create a signing passkey in Settings first.')
  return user
}
function mandateFor(state, id) {
  const mandate = find(state.authorizations, 'intent_id', id, 'Authorization')
  if (mandate.user_id !== requireUser(state).user_id) throw new Error('Authorization not found.')
  return mandate
}
function requireStage(mandate, stage) {
  if (mandate.status === A.EXPIRED || isExpired(mandate)) {
    const error = new Error('This authorization has expired. Create a new brief.')
    if (isExpired(mandate)) error.expiredIntentId = mandate.intent_id
    throw error
  }
  if (mandate.status !== stage) throw new Error('This action is unavailable at the current authorization stage.')
}
function isExpired(mandate) {
  return [A.DRAFT, A.REGISTERED, A.APPROVED].includes(mandate.status) && Date.now() >= Date.parse(mandate.expires_at)
}
function itemFor(state, id) { return state.authorizations.find((item) => item.intent_id === id) }
function isWatching(mandate) {
  return mandate.status === A.APPROVED && !isExpired(mandate) && ['no_match', 'blocked'].includes(mandate.latest_run?.outcome)
}
function publicAuthorization(state, mandate) {
  return { ...mandate, expired: isExpired(mandate), watching: isWatching(mandate), seller_details: state.sellers, category_options: categories, size_options: ['XS', 'S', 'M', 'L', 'XL'], color_options: [...new Set(state.products.flatMap((product) => product.variants.map((variant) => variant.color)))].sort(), can_revoke: !isExpired(mandate) && !TERMINAL_STATES.includes(mandate.status) && (mandate.status !== A.FULFILLING || !state.orders.find((order) => order.order_id === mandate.order_id)?.shipped_at) }
}
function validateColors(state, hard) {
  const colors = new Set(state.products.flatMap((product) => product.variants.map((variant) => variant.color)))
  if (hard.color !== null && colorSet(hard.color).some((color) => !colors.has(color))) throw new Error('Choose a color from the catalogue.')
}
function validateStores(state, allowlist) {
  if (allowlist !== null) for (const id of allowlist) find(state.sellers, 'seller_id', id, 'Store')
}

export const createAuthorization = (draft) => request((state) => {
  const user = requireUser(state)
  draft = normalizeBrief(draft)
  validateRequirements(draft)
  const summary = requireReadyBrief(draft)
  validateColors(state, draft.hard)
  validateStores(state, draft.seller_allowlist)
  validateExpiry(draft.expires_at)
  const created_at = isoTime()
  const mandate = { intent_id: newId('int'), user_id: user.user_id, raw_request: summary, unit_max_price: draft.unit_max_price ?? null,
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
export const getAuthorization = (id) => request((state) => publicAuthorization(state, mandateFor(state, id)), { readOnly: true })
export const getAuthorizations = () => request((state) => state.user ? state.authorizations
  .filter((item) => item.user_id === state.user.user_id && !item.archived)
  .sort((a, b) => b.created_at.localeCompare(a.created_at))
  .map(({ log: _log, run_events: _events, latest_cart: _cart, verdict: _verdict, product_snapshot: _snapshot, latest_run: _run, ...mandate }) => ({ ...mandate, expired: isExpired(mandate), watching: isWatching(itemFor(state, mandate.intent_id)) })) : [], { readOnly: true })
export const updateAuthorization = (id, changes) => request((state) => {
  const mandate = mandateFor(state, id)
  requireStage(mandate, A.DRAFT)
  if (Object.keys(changes).some((key) => !['hard', 'soft', 'unit_max_price', 'seller_allowlist', 'expires_at'].includes(key))) throw new Error('Only requirements, allowed stores and expiry can be edited before registration.')
  if (changes.hard) changes = { ...changes, hard: { ...changes.hard, color: colorSet(changes.hard.color) } }
  validateRequirements({ ...mandate, ...changes, hard: { ...(changes.hard || mandate.hard), color: colorSet((changes.hard || mandate.hard).color) } })
  validateColors(state, changes.hard || mandate.hard)
  validateStores(state, Object.hasOwn(changes, 'seller_allowlist') ? changes.seller_allowlist : mandate.seller_allowlist)
  if (Object.hasOwn(changes, 'expires_at')) validateExpiry(changes.expires_at)
  Object.assign(mandate, structuredClone(changes))
  if (mandate.seller_allowlist !== null) mandate.seller_allowlist.sort()
  return publicAuthorization(state, mandate)
})
export const registerAuthorization = (id) => request(async (state) => {
  const mandate = mandateFor(state, id)
  requireStage(mandate, A.DRAFT)
  validateExpiry(mandate.expires_at)
  if (mandate.hard.max_price === null && mandate.unit_max_price == null) throw new Error('Set a spending limit before confirming the brief.')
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
export const runAuthorization = (id) => request((state) => executeRun(state, id))
async function executeRun(state, id, trigger = 'user', ownerCheck = true) {
  const mandate = ownerCheck ? mandateFor(state, id) : find(state.authorizations, 'intent_id', id, 'Authorization')
  requireStage(mandate, A.APPROVED)
  if (await canonicalHash(signedMandate(mandate)) !== mandate.signed_hash) throw new Error('Signed authorization content changed.')
  mandate.latest_run = { run_id: newId('run'), trigger, state: 'running', outcome: null, reason: null, started_at: isoTime(), ended_at: null }
  const finish = (outcome) => { Object.assign(mandate.latest_run, { state: 'completed', outcome, ended_at: isoTime() }) }
  const { hard } = mandate
  const quantity = hard.qty ?? 1
  const ceilings = [hard.max_price === null ? null : Math.floor(hard.max_price / quantity), mandate.unit_max_price].filter((value) => value != null)
  const filters = { q: '', category: hard.category, color: null, size: hard.size, max_price: ceilings.length ? Math.min(...ceilings) : null }
  // Catalogue search accepts one color; perform a search for each allowed color.
  const searches = (colorSet(hard.color) || [null]).map((color, index) => {
    const query = { ...filters, color }
    const results = searchProducts(state, query, mandate.seller_allowlist)
    return { step: index + 1, actor: 'agent', proposal: { kind: 'search', filters: query, rationale: 'Search an allowed color and the structured clothing requirements.' }, results, at: isoTime() }
  })
  const merged = new Map()
  for (const { results } of searches) for (const result of results) {
    const previous = merged.get(result.product_id)
    if (previous) previous.variants.push(...result.variants.filter((variant) => !previous.variants.some((item) => item.variant_id === variant.variant_id)))
    else merged.set(result.product_id, structuredClone(result))
  }
  const candidates = [...merged.values()].sort((a, b) => a.product_id.localeCompare(b.product_id))
  const preferred = candidates.find((product) => product.product_id === state.preferences[id])
  const product = preferred || candidates[0]
  mandate.run_events = searches.map((event) => ({ ...event, results: event.results.map((candidate) => publicProduct(state, candidate)) }))
  addEvent(mandate, 'agent', `Searched the catalogue: ${candidates.length} matching product(s).`)
  if (!product) {
    finish('no_match')
    mandate.run_note = 'No in-stock product matches the structured filters. No funds were moved. Adjust the brief in a new authorization or revoke this one.'
    return publicAuthorization(state, mandate)
  }
  mandate.latest_cart = null
  mandate.verdict = null
  mandate.checkout_hash = null
  mandate.approval_record = null
  mandate.product_snapshot = null
  mandate.product_hash = null
  const variant = product.variants.find((item) => item.variant_id === state.variantPreferences?.[id]) || product.variants[0]
  const actual = find(find(state.products, 'product_id', product.product_id, 'Product').variants, 'variant_id', variant.variant_id, 'Variant')
  const cart = { intent_id: mandate.intent_id, seller_id: product.seller_id,
    items: [{ variant_id: variant.variant_id, product_id: product.product_id, qty: quantity, unit_price: variant.price }], total: variant.price * quantity, currency: 'SGD' }
  const cart_hash = await canonicalHash(cart)
  mandate.run_events.push({ step: searches.length + 1, actor: 'agent', proposal: { kind: 'pick', variant_id: variant.variant_id, qty: quantity, rationale: 'Select a matching clothing variant for inspection.' }, results: [], at: isoTime() })
  mandate.latest_cart = cart
  mandate.product_snapshot = publicProduct(state, product, [actual])
  mandate.product_hash = await canonicalHash(mandate.product_snapshot)
  mandate.verdict = checkIntent(mandate, product, actual, cart_hash)
  addEvent(mandate, 'rule_engine', `Intent check: ${mandate.verdict.overall}. Review each requirement and its evidence.`)
  if (mandate.mode === M.AUTO && mandate.verdict.overall === 'pass') {
    mandate.checkout_hash = cart_hash
    try {
      await checkout(state, mandate, cart)
    } catch (error) {
      // A failed simulated checkout must not roll back a shared price change.
      if (trigger !== 'price_drop' || !error.message.startsWith('Insufficient wallet balance.')) throw error
      finish('checkout_failed')
      mandate.latest_run.reason = 'insufficient_funds'
      return publicAuthorization(state, mandate)
    }
    finish('checked_out')
    mandate.run_note = 'Every requirement passed. The order is in progress and wallet funds are in escrow.'
  } else {
    const awaitingApproval = mandate.mode === M.CONFIRM && mandate.verdict.overall !== 'fail'
    finish(awaitingApproval ? 'awaiting_approval' : 'blocked')
    mandate.run_note = awaitingApproval ? 'Review the proposed cart and verdicts before approving with your passkey. No funds have moved.' : 'Checkout blocked: at least one requirement failed or could not be verified. No funds have moved.'
  }
  return publicAuthorization(state, mandate)
}
export const approveCart = (id, { idempotencyKey, expectedCartHash } = {}) => request(async (state) => {
  const user = requirePasskey(state)
  const mandate = mandateFor(state, id)
  if (mandate.approval_record?.idempotency_key === idempotencyKey && idempotencyKey && mandate.order_id) return publicAuthorization(state, mandate)
  requireStage(mandate, A.APPROVED)
  if (runInProgress(mandate)) throw new Error('The agent is already running. Wait for its result or refresh.')
  if (mandate.mode !== M.CONFIRM || !mandate.latest_cart || !mandate.verdict) throw new Error('Run the confirmation-mode agent before approving a cart.')
  if (mandate.verdict.overall === 'fail') throw new Error('This cart does not meet your requirements and cannot be approved.')
  const hash = await canonicalHash(mandate.latest_cart)
  if (expectedCartHash && hash !== expectedCartHash) throw new Error('The cart changed. Review the latest purchase before approving.')
  if (mandate.verdict.intent_id !== mandate.intent_id || mandate.verdict.cart_hash !== hash) throw new Error('The cart changed. Run the agent again before approving.')
  mandate.approval_record = { intent_id: mandate.intent_id, cart_hash: hash, credential_id: `demo_${user.user_id}`, assertion: { authenticator_data: 'simulated', client_data_json: 'simulated', signature: 'simulated' }, approved_at: isoTime(), idempotency_key: idempotencyKey || newId('req') }
  mandate.checkout_hash = hash
  await checkout(state, mandate, mandate.latest_cart, mandate.approval_record)
  return publicAuthorization(state, mandate)
})
export const revokeAuthorization = (id) => request((state) => {
  const mandate = mandateFor(state, id)
  if (isExpired(mandate)) transition(mandate, A.EXPIRED, 'platform_ops', 'Authorization had already expired before revocation.')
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

export const getOrders = () => request((state) => state.user ? state.orders.filter((order) => state.authorizations.find((mandate) => mandate.intent_id === order.intent_id)?.user_id === state.user.user_id).map((order) => orderView(state, order)) : [], { readOnly: true })
export const getOrder = (id) => request((state) => orderView(state, find(state.orders, 'order_id', id, 'Order')), { readOnly: true })
export const getOrderRequirements = (id) => getAuthorization(id)
export const markShipped = (id) => request((state) => {
  requireUser(state)
  const order = find(state.orders, 'order_id', id, 'Order')
  const mandate = find(state.authorizations, 'intent_id', order.intent_id, 'Authorization')
  requireStage(mandate, A.FULFILLING)
  if (order.shipped_at || order.escrow !== 'HELD') throw new Error('This order cannot be shipped again.')
  order.shipped_at = isoTime()
  addEvent(mandate, 'platform_ops', 'Demo shipment recorded. Revocation is now unavailable.')
  return orderView(state, order, false)
})
export const markDelivered = (id, { matches }) => request((state) => {
  requireUser(state)
  const order = find(state.orders, 'order_id', id, 'Order')
  const mandate = find(state.authorizations, 'intent_id', order.intent_id, 'Authorization')
  requireStage(mandate, A.FULFILLING)
  if (!order.shipped_at || order.delivered_at || order.escrow !== 'HELD' || typeof matches !== 'boolean') throw new Error('Ship the order before recording a delivery outcome.')
  order.delivered_at = isoTime()
  transfer(state, 'escrow', matches ? `seller:${order.cart.seller_id}` : `wallet:${mandate.user_id}`, order.amount, matches ? 'release' : 'refund', order.order_id)
  order.escrow = matches ? 'RELEASED' : 'REFUNDED'
  transition(mandate, matches ? (order.verdict || mandate.verdict).constraints.some((check) => check.result === 'exception') ? A.COMPLETED_WITH_EXCEPTIONS : A.COMPLETED : A.FAILED, 'platform_ops', matches ? 'Delivery confirmed against the approved purchase. Escrow released to the seller.' : 'Delivery mismatch dispute resolved with a refund to the wallet.')
  return orderView(state, order, false)
})
export const getWallet = () => request((state) => {
  const account = `wallet:${requireUser(state).user_id}`
  const entries = state.ledger.filter((entry) => entry.account === account).toReversed().map((entry) => {
    const transfer = state.transfers.find((item) => item.transfer_id === entry.ref)
    return { ...entry, kind: entry.kind || transfer?.kind || null, order_id: entry.order_id ?? transfer?.order_id ?? null }
  })
  const held = state.orders.filter((order) => state.authorizations.find((mandate) => mandate.intent_id === order.intent_id)?.user_id === state.user.user_id && order.escrow === 'HELD').reduce((sum, order) => sum + order.amount, 0)
  return { balance: balance(state, account), currency: 'SGD', entries, escrow: held, escrow_held: held }
}, { readOnly: true })
export const addDemoFunds = (amount, idempotencyKey = newId('req')) => request((state) => {
  if (!Number.isSafeInteger(amount) || amount < 1 || amount > 100000) throw new Error('Add between SGD 0.01 and SGD 1,000 per demo top-up.')
  transfer(state, 'seed', `wallet:${requireUser(state).user_id}`, amount, 'seed', null, idempotencyKey)
  return { balance: balance(state, `wallet:${state.user.user_id}`) }
})

export const setDemoPrice = (id, price) => request(async (state) => {
  const user = requireUser(state)
  if (!Number.isSafeInteger(price) || price < 1 || price > 1000000) throw new Error('Choose a unit price between SGD 0.01 and SGD 10,000.')
  const product = state.products.find((item) => item.variants.some((variant) => variant.variant_id === id))
  if (!product) throw new Error('Variant not found.')
  const variant = product.variants.find((item) => item.variant_id === id)
  const previous_price = variant.price
  variant.price = price
  const runs_started = []
  if (price < previous_price) {
    const watching = state.authorizations.filter((mandate) => isWatching(mandate) && mandate.hard.category !== null && mandate.hard.category === product.category)
    for (const mandate of watching) {
      await executeRun(state, mandate.intent_id, 'price_drop', false)
      if (mandate.user_id === user.user_id) runs_started.push({ intent_id: mandate.intent_id, run_id: mandate.latest_run.run_id })
    }
  }
  return { variant_id: id, product_id: product.product_id, previous_price, price, runs_started }
})

// Prepare ordinary, editable demo-store records, preserving older history.
export const prepareAuthorizationSamples = () => request(async (state) => {
  const user = requireUser(state)
  const previous = state.authorization_samples?.[user.user_id]
  if (previous) {
    const watching = state.authorizations.filter((item) => previous.includes(item.intent_id) && !item.order_id && isWatching(item))
    const keep = watching.find((item) => item.seller_allowlist?.includes('sel_03')) || watching[0]
    const redundant = watching.filter((item) => item !== keep)
    for (const mandate of redundant) {
      transition(mandate, A.REVOKED, 'user', 'Duplicate price-watch sample removed; monitoring stopped.')
      mandate.archived = true
    }
    return state.authorization_samples[user.user_id] = previous.filter((id) => !redundant.some((item) => item.intent_id === id))
  }
  const owned = state.authorizations.filter((item) => item.user_id === user.user_id)
  if (owned.some((item) => !isExpired(item) && !TERMINAL_STATES.includes(item.status))) throw new Error('Finish or revoke your active authorizations before preparing the sample list.')
  const selected = []
  const makeSample = async (sellerId, budget, expired = false) => {
    const product = state.products.find((item) => item.seller_id === sellerId && item.category === 'Trousers' && item.variants.some((variant) => variant.size === 'M' && variant.stock > 0) && /relaxed fit/i.test(item.detail_desc))
    if (!product) throw new Error('The sample store needs in-stock relaxed-fit trousers in size M.')
    const variant = product.variants.find((item) => item.size === 'M' && item.stock > 0)
    const mandate = { intent_id: newId('int'), user_id: user.user_id,
      raw_request: `${variant.color.toLowerCase()} cotton joggers, size M, under SGD ${budget / 100}, relaxed fit`,
      hard: { category: product.category, color: [variant.color], size: variant.size, max_price: budget, qty: 1 },
      soft: [{ id: 's1', text: 'cotton' }, { id: 's2', text: 'relaxed fit' }],
      mode: M.AUTO, seller_allowlist: [sellerId], expires_at: expiryFromInput(singaporeDate(Date.now() + (expired ? -86400000 : 7 * 86400000))),
      status: A.APPROVED, created_at: isoTime(), signature: { credential_id: `demo_${user.user_id}`, authenticator_data: 'simulated', client_data_json: 'simulated', signature: 'simulated' },
      checkout_hash: null, latest_cart: null, verdict: null, order_id: null, approval_record: null, log: [], run_events: [] }
    mandate.registered_hash = mandate.signed_hash = await canonicalHash(signedMandate(mandate))
    addEvent(mandate, 'user', 'Local sample brief created and signed with a simulated passkey.', null, A.APPROVED)
    state.authorizations.push(mandate)
    state.preferences[mandate.intent_id] = product.product_id
    state.variantPreferences ??= {}
    state.variantPreferences[mandate.intent_id] = variant.variant_id
    return { mandate, variant }
  }
  for (const status of [A.REVOKED, A.EXPIRED, A.FAILED, A.COMPLETED]) {
    let mandate = owned.find((item) => status === A.EXPIRED ? item.status === A.EXPIRED || isExpired(item) : item.status === status)
    if (!mandate) {
      const sample = await makeSample('sel_03', 6000, status === A.EXPIRED)
      mandate = sample.mandate
      if ([A.REVOKED, A.EXPIRED].includes(status)) transition(mandate, status, status === A.EXPIRED ? 'platform_ops' : 'user', status === A.EXPIRED ? 'Sample permission expired before purchase.' : 'Sample authorization revoked before purchase.')
      else {
        const price = sample.variant.price
        if (balance(state, `wallet:${user.user_id}`) < price) transfer(state, 'seed', `wallet:${user.user_id}`, price, 'seed')
        await executeRun(state, mandate.intent_id)
        if (!mandate.order_id) throw new Error('The sample purchase needs a passing catalog listing.')
        const order = state.orders.find((item) => item.order_id === mandate.order_id)
        order.shipped_at = order.delivered_at = isoTime()
        const matches = status === A.COMPLETED
        transfer(state, 'escrow', matches ? `seller:${order.cart.seller_id}` : `wallet:${user.user_id}`, order.amount, matches ? 'release' : 'refund', order.order_id)
        order.escrow = matches ? 'RELEASED' : 'REFUNDED'
        transition(mandate, status, 'platform_ops', matches ? 'Sample delivery matched; escrow released to the seller.' : 'Sample delivery did not match; escrow refunded to the wallet.')
      }
    }
    selected.push(mandate.intent_id)
  }
  // One signed watch with no currently affordable matching variant.
  for (const sellerId of ['sel_03']) {
    const minimum = Math.min(...state.products.filter((item) => item.category === 'Trousers' && item.seller_id === sellerId).flatMap((item) => item.variants.filter((variant) => variant.stock > 0 && variant.size === 'M').map((variant) => variant.price)))
    const { mandate } = await makeSample(sellerId, Math.max(1, Math.floor(minimum / 2)))
    await executeRun(state, mandate.intent_id)
    selected.push(mandate.intent_id)
  }
  for (const mandate of state.authorizations.filter((item) => item.user_id === user.user_id)) mandate.archived = !selected.includes(mandate.intent_id)
  state.authorization_samples ??= {}
  state.authorization_samples[user.user_id] = selected
  return selected
})

function orderView(state, order, checkOwner = true) {
  const mandate = checkOwner ? mandateFor(state, order.intent_id) : find(state.authorizations, 'intent_id', order.intent_id, 'Authorization')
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
