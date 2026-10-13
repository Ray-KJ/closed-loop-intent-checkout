import { request, newId } from './store'
import { categories } from '../mocks/products'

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
  const at = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z')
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
