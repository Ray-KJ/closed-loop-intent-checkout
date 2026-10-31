import { ApiError, coreRequest, readEventStream } from './http'
import { isCollectionPreview } from './config'
import { demoUsers } from '../mocks/user'
import { makeDraft, welcomeMessage } from '../mocks/agent'
import { validateRequirements } from './requirements'
import { normalizeBrief, wireBrief, applyCollectionResult, requireReadyBrief } from '../lib/brief'
import { validateExpiry } from '../lib/authorization'
import { colorSet } from '../lib/colors'
import { enrollPasskey, signWithPasskey } from '../lib/webauthn'
import { mandateView as view, singleFields, orderView, walletView } from './views'
import { followProgress } from './progress'
import { runInProgress } from '../lib/purchase'

const USER_KEY = 'relay.core.user'
// Leave room for the proposed Core 50 s / LLM 45 s budget; never retry in the UI.
const LLM_REQUEST_TIMEOUT_MS = 60000
let selectedId = null
try { selectedId = localStorage.getItem(USER_KEY) } catch { /* Session survives in memory. */ }
export function getDemoUsers() {
  // Core seeds the same identities; no /demo/users endpoint is used.
  const users = import.meta.env.VITE_DEMO_USERS_JSON ? JSON.parse(import.meta.env.VITE_DEMO_USERS_JSON) : demoUsers
  if (!Array.isArray(users) || users.some((user) => !user.user_id || !user.email)) throw new Error('Configure the seeded Core users in VITE_DEMO_USERS_JSON.')
  return Promise.resolve(users)
}
const call = (path, options) => {
  if (isCollectionPreview && options?.method && options.method !== 'GET' && path !== '/intents/collect') throw new Error('Live chat preview is for requirement testing only. Purchasing, signing and account changes are disabled.')
  return coreRequest(path, { userId: selectedId, ...options })
}
const intentPath = (id) => `/intents/${encodeURIComponent(id)}`
const orderPath = (id) => `/orders/${encodeURIComponent(id)}`
function select(id) {
  selectedId = id
  try { if (id) localStorage.setItem(USER_KEY, id); else localStorage.removeItem(USER_KEY) } catch { /* In-memory fallback. */ }
}
export async function getUser() {
  if (!selectedId) return null
  const user = (await getDemoUsers()).find((item) => item.user_id === selectedId)
  if (!user) { select(null); return null }
  const credentials = await call('/passkeys')
  return { ...user, hasPasskey: credentials.length > 0 }
}
export async function signIn({ user_id }) {
  if (!(await getDemoUsers()).some((user) => user.user_id === user_id)) throw new Error('Choose a known demo user.')
  const previous = selectedId
  select(user_id)
  try { return await getUser() } catch (error) { select(previous); throw error }
}
export const signOut = async () => { select(null); return null }
export async function createPasskey() {
  try {
    const options = await call('/passkeys/register/begin', { method: 'POST' })
    await call('/passkeys/register/finish', { method: 'POST', body: await enrollPasskey(options) })
  } catch (error) {
    if (!error.reasons?.includes('already_enrolled')) throw error
    const user = await getUser()
    if (!user?.hasPasskey) throw error
    return user
  }
  return getUser()
}
export const getSellers = () => call('/catalog/sellers')
export const getCatalogueOptions = () => call('/catalog/options')
export async function getProducts(filters = {}) {
  const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value != null && value !== ''))
  const [data, { sellers }] = await Promise.all([call(`/catalog/search${query.size ? `?${query}` : ''}`), getSellers()])
  return { ...data, products: data.products.map((product) => withSeller(product, sellers)) }
}
function withSeller(product, sellers) {
  return { ...product, seller_name: sellers.find((seller) => seller.seller_id === product.seller_id)?.name || product.seller_id }
}
export async function getProduct(id) {
  const [product, { sellers }] = await Promise.all([call(`/catalog/products/${encodeURIComponent(id)}`), getSellers()])
  return withSeller(product, sellers)
}

let savedDraft = null
const draftKey = () => `${isCollectionPreview ? 'relay.preview.brief.v1' : 'relay.core.brief.v1'}.${selectedId}`
function readSavedDraft() {
  try { return JSON.parse(localStorage.getItem(draftKey())) || savedDraft } catch { return savedDraft }
}
export async function getAgentSetup(productId, variantId) {
  const [product, options, { sellers }] = await Promise.all([productId ? getProduct(productId) : null, getCatalogueOptions(), getSellers()])
  const variant = product && (variantId ? product.variants.find((item) => item.variant_id === variantId) : product.variants[0])
  if (product && !variant) throw new Error('Variant not found.')
  const startingPoint = product ? { ...product, variants: [variant] } : null
  const stored = readSavedDraft()
  const saved = stored?.user_id === selectedId && stored.draft?.hard && Array.isArray(stored.draft.soft) && (stored.draft.startingProductId ?? stored.draft.referenceProductId) === (productId || null) && (stored.draft.startingVariantId ?? stored.draft.referenceVariantId) === (variant?.variant_id || null) ? stored : null
  return { ...options, sellers, product: startingPoint, draft: saved ? normalizeBrief(saved.draft) : makeDraft(startingPoint), messages: saved?.messages, message: welcomeMessage }
}
export async function saveAgentDraft(draft, messages) {
  if (!selectedId) throw new Error('Choose a demo user first.')
  draft = normalizeBrief(draft)
  validateRequirements(draft, { allowIncomplete: true }); validateExpiry(draft.expires_at)
  savedDraft = { user_id: selectedId, draft: normalizeBrief(draft), messages: structuredClone(messages) }
  try { localStorage.setItem(draftKey(), JSON.stringify(savedDraft)) } catch { /* In-memory fallback. */ }
  return true
}
export async function sendAgentMessage(message, draft) {
  if (!message.trim()) throw new Error('Write a request first.')
  draft = normalizeBrief(draft)
  validateRequirements(draft, { allowIncomplete: true })
  // C34: Core owns vocabulary and relays the bare collection result.
  // Never call LLM directly or treat legacy defaults as confirmed answers.
  let data
  try {
    data = await call('/intents/collect', { method: 'POST', timeoutMs: LLM_REQUEST_TIMEOUT_MS, body: { raw_request: message, current: wireBrief(draft),
      confirmed_fields: draft.collection?.confirmed_fields || [], pending_switch: Boolean(draft.collection?.pending_switch),
    } })
  } catch (error) {
    if (error.status === 404 || error.status === 405) {
      throw new Error('The chat service has not enabled requirement collection yet. Your brief is unchanged. Complete the form to review your purchase, or try chat after the service is updated.')
    }
    if (error.reasons?.some((reason) => reason === 'llm_unavailable' || reason === 'request_timeout')) {
      throw new ApiError('The chat service could not update your brief. Your existing choices are unchanged. Wait a moment, then resend this message.', error.status, error.detail)
    }
    throw error
  }
  return applyCollectionResult(draft, data)
}
export async function clearAgentDraft() {
  savedDraft = null
  try { localStorage.removeItem(draftKey()) } catch { /* Storage unavailable. */ }
}
function slotFields({ hard, soft, unit_max_price = null, slot_id = 'slot1' }) {
  return { slots: [{ id: slot_id, hard: { ...hard, color: colorSet(hard.color), max_price: unit_max_price }, soft }], max_total: hard.max_price }
}
export async function createAuthorization(draft) {
  draft = normalizeBrief(draft)
  validateRequirements(draft); validateExpiry(draft.expires_at)
  const summary = requireReadyBrief(draft)
  const created = await call('/intents', { method: 'POST', timeoutMs: LLM_REQUEST_TIMEOUT_MS, body: { raw_request: summary, mode: draft.mode } })
  const id = created.intent_id || created.mandate?.intent_id
  await updateAuthorization(id, { hard: draft.hard, soft: draft.soft, unit_max_price: draft.unit_max_price, seller_allowlist: draft.seller_allowlist, expires_at: draft.expires_at })
  savedDraft = null
  try { localStorage.removeItem(draftKey()) } catch { /* Storage unavailable. */ }
  return getAuthorization(id)
}
export const getAuthorizations = async () => (await call('/intents')).map((mandate) => view(mandate))
export async function getAuthorization(id) {
  const [data, { sellers }, options] = await Promise.all([call(intentPath(id)), getSellers(), getCatalogueOptions()])
  return { ...view(data), seller_details: sellers, color_options: options.colors, category_options: options.categories, size_options: options.sizes }
}
export async function updateAuthorization(id, changes) {
  const { hard, soft, unit_max_price, ...permissions } = changes
  let body = permissions
  if (hard || soft || unit_max_price !== undefined) {
    const stored = await call(intentPath(id))
    const current = singleFields(stored.mandate)
    body = { ...permissions, ...slotFields({ ...current, hard: hard || current.hard, soft: soft || current.soft, unit_max_price: unit_max_price === undefined ? current.unit_max_price : unit_max_price }) }
  }
  return view(await call(intentPath(id), { method: 'PATCH', body }))
}
export async function registerAuthorization(id) {
  await call(`${intentPath(id)}/register`, { method: 'POST' })
  return getAuthorization(id)
}
export async function approveAuthorization(id) {
  const detail = await getAuthorization(id)
  const options = detail.signing_options
  if (!options) throw new Error('This authorization cannot be signed now. Refresh its status and check whether it has expired.')
  await call(`${intentPath(id)}/sign`, { method: 'POST', body: await signWithPasskey(options) })
  return getAuthorization(id)
}
export async function runAuthorization(id) {
  const result = await call(`${intentPath(id)}/run`, { method: 'POST' })
  return { ...result, run_started: true }
}
export async function approveCart(id, { idempotencyKey, expectedCartHash } = {}) {
  const detail = await getAuthorization(id)
  if (runInProgress(detail)) throw new ApiError('The agent is already running. Wait for its result or refresh.', 409, { reasons: ['run_in_progress'] })
  if (expectedCartHash && detail.verdict?.cart_hash !== expectedCartHash) throw new Error('The cart changed. Review the latest purchase before approving.')
  if (detail.verdict?.overall === 'fail') throw new Error('This cart does not meet your requirements and cannot be approved.')
  if (!detail.cart_approval_options) throw new Error('Core must supply cart_approval_options before this cart can be signed.')
  await call(`${intentPath(id)}/approve-cart`, { method: 'POST', body: await signWithPasskey(detail.cart_approval_options), headers: { 'Idempotency-Key': idempotencyKey || crypto.randomUUID() } })
  return getAuthorization(id)
}
export async function revokeAuthorization(id) {
  await call(`${intentPath(id)}/revoke`, { method: 'POST' })
  return getAuthorization(id)
}
export const getOrders = async () => (await call('/orders')).orders.map(orderView)
export const getOrder = async (id) => orderView(await call(orderPath(id)))
export async function getOrderRequirements(id) {
  const { mandate } = await call(intentPath(id))
  return { ...mandate, ...singleFields(mandate) }
}
export async function markShipped(id) { return orderView(await call(`${orderPath(id)}/ship`, { method: 'POST' })) }
export async function markDelivered(id, body) { return orderView(await call(`${orderPath(id)}/deliver`, { method: 'POST', body })) }
export const getWallet = async () => walletView(await call('/wallet'))
export const createTopUp = (amount) => call('/wallet/topup', { method: 'POST', body: { amount } })
export const addDemoFunds = async (amount, idempotencyKey = crypto.randomUUID()) => {
  if (!Number.isSafeInteger(amount) || amount < 1 || amount > 100000) throw new Error('Add between SGD 0.01 and SGD 1,000 per demo top-up.')
  return walletView(await call('/wallet/demo-funds', { method: 'POST', body: { amount }, headers: { 'Idempotency-Key': idempotencyKey } }))
}
export const setDemoPrice = (id, price) => call(`/demo/variants/${encodeURIComponent(id)}/price`, { method: 'POST', body: { price } })
export function watchAuthorization(id, onEvent, onError) {
  const userId = selectedId
  return followProgress({
    connect: (options) => readEventStream(`${intentPath(id)}/events`, { userId, ...options }),
    snapshot: async (signal) => view(await coreRequest(intentPath(id), { userId, signal })),
    active: () => selectedId === userId,
    onEvent, onError,
  })
}
