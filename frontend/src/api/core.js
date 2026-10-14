import { coreRequest, readEventStream } from './http'
import { CORE_INTENT_SCHEMA } from './config'
import { demoUsers } from '../mocks/user'
import { makeDraft, welcomeMessage } from '../mocks/agent'
import { validateRequirements } from './requirements'
import { validateExpiry } from '../lib/authorization'
import { colorSet } from '../lib/colors'
import { enrollPasskey, signWithPasskey } from '../lib/webauthn'
import { TERMINAL_STATES } from '../lib/status'

const USER_KEY = 'relay.core.user'
let selectedId = null
try { selectedId = localStorage.getItem(USER_KEY) } catch { /* Session survives in memory. */ }
export function getDemoUsers() {
  // A manifest avoids depending on an undecided /demo/users bootstrap endpoint.
  const users = import.meta.env.VITE_DEMO_USERS_JSON ? JSON.parse(import.meta.env.VITE_DEMO_USERS_JSON) : demoUsers
  if (!Array.isArray(users) || users.some((user) => !user.user_id || !user.email)) throw new Error('Configure the seeded Core users in VITE_DEMO_USERS_JSON.')
  return Promise.resolve(users)
}
const call = (path, options) => coreRequest(path, { userId: selectedId, ...options })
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
  const options = await call('/passkeys/register/begin', { method: 'POST' })
  await call('/passkeys/register/finish', { method: 'POST', body: await enrollPasskey(options) })
  return getUser()
}
export const getSellers = () => call('/catalog/sellers')
export const getCatalogueOptions = () => call('/catalog/options')
export async function getProducts(filters = {}) {
  const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value != null && value !== ''))
  const data = await call(`/catalog/search${query.size ? `?${query}` : ''}`)
  return { ...data, products: data.products.map((product) => ({ ...product, seller_name: product.seller_name || product.seller_id })) }
}
export const getProduct = (id) => call(`/catalog/products/${encodeURIComponent(id)}`)

let savedDraft = null
export async function getAgentSetup(productId, variantId) {
  const [product, options, { sellers }] = await Promise.all([productId ? getProduct(productId) : null, getCatalogueOptions(), getSellers()])
  const variant = product && (variantId ? product.variants.find((item) => item.variant_id === variantId) : product.variants[0])
  if (product && !variant) throw new Error('Variant not found.')
  const startingPoint = product ? { ...product, variants: [variant] } : null
  const saved = savedDraft?.user_id === selectedId && savedDraft.draft.referenceProductId === (productId || null) && savedDraft.draft.referenceVariantId === (variant?.variant_id || null) ? savedDraft : null
  return { ...options, sellers, product: startingPoint, draft: saved?.draft || makeDraft(startingPoint), messages: saved?.messages, message: welcomeMessage }
}
export async function saveAgentDraft(draft, messages) {
  if (!selectedId) throw new Error('Choose a demo user first.')
  validateRequirements(draft); validateExpiry(draft.expires_at)
  savedDraft = { user_id: selectedId, draft: structuredClone(draft), messages: structuredClone(messages) }
  return true
}
export async function sendAgentMessage(message, draft) {
  if (!message.trim()) throw new Error('Write a request first.')
  // This additive conversation API still needs agreement with Core.
  const data = await call('/intents/parse', { method: 'POST', body: { raw_request: message, current: CORE_INTENT_SCHEMA === 'slots' ? slotFields(draft) : { hard: draft.hard, soft: draft.soft } } })
  return { patch: { raw_request: message, ...singleFields(data.patch || data) }, reply: data.reply || 'Review the parsed requirements before signing.' }
}
function slotFields({ hard, soft }) {
  return { slots: [{ id: 'slot1', hard: { ...hard, color: colorSet(hard.color), max_price: null }, soft }], max_total: hard.max_price }
}
function singleFields(value) {
  if (!value.slots) return value
  if (value.slots.length !== 1) throw new Error('This frontend supports one product per purchase. Ask Core to return one item.')
  const slot = value.slots[0]
  return { hard: { ...slot.hard, max_price: value.max_total ?? (slot.hard.max_price == null ? null : slot.hard.max_price * slot.hard.qty) }, soft: slot.soft }
}
function view(data) {
  const mandate = data.mandate || data
  const fields = singleFields(mandate)
  const value = { ...mandate, ...fields, ...Object.fromEntries(Object.entries(data).filter(([key]) => key !== 'mandate')), run_events: data.run_events || mandate.run_events || [], log: data.log || mandate.log || [] }
  if (value.verdict) value.verdict = { ...value.verdict, constraints: value.verdict.constraints.map((check) => ({ ...check, constraint: check.constraint.replace(/^slot1\./, '').replace(/^max_total$/, 'hard.max_price') })) }
  value.can_revoke = data.can_revoke ?? (!TERMINAL_STATES.includes(mandate.status) && mandate.status !== 'FULFILLING')
  return value
}
export async function createAuthorization(draft) {
  validateRequirements(draft); validateExpiry(draft.expires_at)
  const created = await call('/intents', { method: 'POST', body: { raw_request: draft.raw_request, mode: draft.mode } })
  const id = created.intent_id || created.mandate?.intent_id
  await updateAuthorization(id, { hard: draft.hard, soft: draft.soft, seller_allowlist: draft.seller_allowlist, expires_at: draft.expires_at })
  savedDraft = null
  return getAuthorization(id)
}
export const getAuthorizations = async () => (await call('/intents')).map((mandate) => view(mandate))
export async function getAuthorization(id) {
  const [data, { sellers }, options] = await Promise.all([call(intentPath(id)), getSellers(), getCatalogueOptions()])
  return { ...view(data), seller_details: sellers, color_options: options.colors }
}
export async function updateAuthorization(id, changes) {
  const { hard, soft, ...permissions } = changes
  const body = hard ? { ...permissions, ...(CORE_INTENT_SCHEMA === 'slots' ? slotFields({ hard, soft }) : { hard, soft }) } : permissions
  return view(await call(intentPath(id), { method: 'PATCH', body }))
}
const signingOptions = new Map()
export async function registerAuthorization(id) {
  const options = await call(`${intentPath(id)}/register`, { method: 'POST' })
  signingOptions.set(id, options)
  return getAuthorization(id)
}
export async function approveAuthorization(id) {
  // Reloaded REGISTERED records require Core to expose the original options in detail.
  const options = signingOptions.get(id) || (await getAuthorization(id)).signing_options
  if (!options) throw new Error('Core must supply signing_options to resume a registered authorization after reload.')
  await call(`${intentPath(id)}/sign`, { method: 'POST', body: await signWithPasskey(options) })
  signingOptions.delete(id)
  return getAuthorization(id)
}
export async function runAuthorization(id) {
  await call(`${intentPath(id)}/run`, { method: 'POST' })
  return { intent_id: id, run_started: true }
}
export async function approveCart(id, { idempotencyKey } = {}) {
  const detail = await getAuthorization(id)
  if (!detail.cart_approval_options) throw new Error('Core must supply cart_approval_options before this cart can be signed.')
  await call(`${intentPath(id)}/approve-cart`, { method: 'POST', body: await signWithPasskey(detail.cart_approval_options), headers: { 'Idempotency-Key': idempotencyKey } })
  return getAuthorization(id)
}
export async function revokeAuthorization(id) {
  await call(`${intentPath(id)}/revoke`, { method: 'POST' })
  return getAuthorization(id)
}
export const getOrders = async () => (await call('/orders')).orders
export const getOrder = (id) => call(orderPath(id))
export async function markShipped(id) { await call(`${orderPath(id)}/ship`, { method: 'POST' }); return getOrder(id) }
export async function markDelivered(id, body) { await call(`${orderPath(id)}/deliver`, { method: 'POST', body }); return getOrder(id) }
export const getWallet = () => call('/wallet')
export const createTopUp = (amount) => call('/wallet/topup', { method: 'POST', body: { amount } })
export const addDemoFunds = async () => { throw new Error('Demo funds are unavailable in Core mode. Use a Stripe test top-up.') }
export function watchAuthorization(id, onEvent, onError) {
  const controller = new AbortController()
  readEventStream(`${intentPath(id)}/events`, { userId: selectedId, signal: controller.signal, onEvent }).then(() => onEvent({ event: 'stream.closed' })).catch((error) => { if (error.name !== 'AbortError') onError(error) })
  return () => controller.abort()
}
