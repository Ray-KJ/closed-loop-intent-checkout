import { request, newId, addEvent, transition } from './store'
import { categories } from '../mocks/products'
import { makeDraft, welcomeMessage } from '../mocks/agent'
import { parseRequirements, validateRequirements } from './requirements'
import { isoTime, validateExpiry } from '../lib/authorization'
import { AUTHORIZATION_STATUS as A } from '../lib/status'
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

/** Initial demo funds only; purchase and escrow transfers arrive with the wallet flow. */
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
  if (mandate.status === A.EXPIRED) throw new Error('This authorization has expired. Create a new brief.')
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
  addEvent(mandate, 'user', 'Purchase brief created with your selected expiry date and time.', null, A.DRAFT)
  state.authorizations.unshift(mandate)
  state.preferences[mandate.intent_id] = draft.referenceProductId || null
  state.agentDraft = null
  return publicAuthorization(state, mandate)
})
export const getAuthorization = (id) => request((state) => publicAuthorization(state, mandateFor(state, id)))
export const getAuthorizations = () => request((state) => state.user ? state.authorizations
  .filter((item) => item.user_id === state.user.user_id)
  .map((item) => ({ ...publicAuthorization(state, item), can_revoke: [A.DRAFT, A.REGISTERED, A.APPROVED].includes(item.status) })) : [])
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
  return mandate
})
export const revokeAuthorization = (id) => request((state) => {
  const mandate = mandateFor(state, id)
  if (mandate.status === A.EXPIRED) return publicAuthorization(state, mandate)
  if (![A.DRAFT, A.REGISTERED, A.APPROVED].includes(mandate.status)) throw new Error('This authorization can no longer be revoked before payment.')
  transition(mandate, A.REVOKED, 'user', 'Authorization revoked before payment; no funds were moved.')
  return publicAuthorization(state, mandate)
})
